"""AI personal opening line (Ray 16 Dec 16:00 UK, via the lead) - BUILT OFF until Ray approves real samples.

What it does when switched on (limits contact_rules.ai_personal_line: true AND a monthly cap above 0):
  for a first contact-form message in Ray's 'pro' set, or Ray's big-manager email, Claude (the cheap model, no
  thinking) reads the firm's OWN website text that the checker already has in its page cache - nothing is fetched,
  nothing from any other site, no people - and writes ONE true sentence about the firm (what kind of firm, what it
  manages, the area it covers). The sentence goes straight after Ray's "I'm Ray, Manager at ConstFix Ltd, ..." intro;
  the rest is Ray's approved message, unchanged.

The guard (any failure -> Ray's standard message without the line, nothing else changes):
  - one sentence starting 'I see', 5-25 plain words, ending with a full stop;
  - nothing about us (we / our / ConstFix), no numbers, prices, times, gas / boilers, certification or accreditation
    words, no names of people ('founded by', 'Mr', ...), no links, e-mail addresses, quotes, HTML or '!';
  - every capitalised word in it appears in the firm's own site text (nothing invented);
  - the whole message then passes check_form_message (Ray's phrase rules) and stays within the word limit for a
    message with a line (forms 105, emails email.max_body_words_with_line);
  - written in plain words (wording.waf_safe) so a genuine message never looks like code to a site's firewall.
It is never used to get past a firewall or spam filter: on a content-filter refusal the existing plain resend ->
minimal -> stop rule stays as it is (forms/reword.py) - this line is for relevance only.

Cost: its own budget line - spend provider 'anthropic_lines', capped by limits contact_rules.ai_line_monthly_usd
(default 0 = nothing is spent). Messages with the line: body_variant 'ai-line', personal_line 2, so the variant
reports compare them with Ray's pro set.

Read-only preview for Ray (on the diagnostics allowlist; nothing is stored or sent):
    python -m leadbot.outreach_mail.ai_line --preview --n 10
It writes the line for up to 10 real verified firms (its own small preview allowance, ai_line_preview_usd, default
$0.05 a month) and prints firm, website and the full message.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

PROVIDER = "anthropic_lines"
VARIANT = "ai-line"
PERSONAL_LINE_AI = 2
MAX_WORDS, MIN_WORDS = 25, 5
SITE_CHARS = 2500
PREVIEW_CAP_DEFAULT = 0.05

SYSTEM = (
    "You write one sentence for a repairs contractor's enquiry to a UK property firm. Using ONLY the firm's own "
    "website text given to you, state one plain, true, specific thing about the firm: what kind of firm it is, what "
    "it manages or does, or the area it covers. Rules: exactly one sentence of at most 25 words; start with 'I see' "
    "(for example: I see you manage blocks of flats across south-west London.); everyday words; no names of people; "
    "no numbers, prices, dates or times; no praise or flattery; nothing about the sender or their services; nothing "
    "the text does not say. If the text does not clearly say any of this, answer exactly NONE.")

BANNED = re.compile(
    r"\b(?:we|our|ours|us|constfix)\b|[£$€]|\d|\bprice|\bcost|\bfree\b|\bcheap|\bdiscount|\bhours?\b|\bminutes?\b|"
    r"\bsame[- ]day\b|\bresponse\b|\barriv|\bgas\b|boiler|certif|accredit|\bapproved\b|\blicen[cs]ed\b|\bregistered\b|"
    r"\bguarantee|\bfounded\s+by|\b(?:run|led|owned|managed)\s+by\s+[A-Z]|\b(?:mr|mrs|ms|miss|dr)\b\.?|"
    r"https?://|www\.|@|<|>|!|\"|“|”|\bbest\b|\bleading\b|\bpremier\b|\bexcellent\b|\bimpressive\b", re.I)


def _cfg(ctx, key: str, default):
    try:
        return ctx.limits.get("contact_rules", key, default=default)
    except Exception:                                            # noqa: BLE001
        return default


def enabled(ctx) -> bool:
    v = _cfg(ctx, "ai_personal_line", False)
    return v is True or str(v).strip().lower() in ("true", "yes", "on", "1")


def cap_usd(ctx, preview: bool = False) -> float:
    try:
        return float(_cfg(ctx, "ai_line_preview_usd" if preview else "ai_line_monthly_usd",
                          PREVIEW_CAP_DEFAULT if preview else 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def spent_this_month(db, note: str | None = None) -> float:
    month = datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")
    if note:
        return float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND note=? AND ts>=?",
                               (PROVIDER, note, month), 0.0) or 0)
    return float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND ts>=?", (PROVIDER, month), 0.0) or 0)


def _base(host: str) -> str:
    h = (host or "").lower().removeprefix("www.")
    return h


def site_text(ctx, firm, limit: int = SITE_CHARS) -> str:
    """The firm's OWN pages the checker already fetched (the page cache only - nothing is fetched here)."""
    fetcher = getattr(ctx, "fetcher", None)
    if fetcher is None or not hasattr(fetcher, "_cache_path"):
        return ""
    own = _base(firm["domain"] or urlparse(firm["website"] or "").hostname or "")
    urls = []
    for u in (firm["website"], firm["fact_url"] if "fact_url" in firm.keys() else None):
        if u and u not in urls:
            urls.append(u)
    parts: list[str] = []
    for u in urls:
        host = _base(urlparse(u).hostname or "")
        if not own or not (host == own or host.endswith("." + own)):
            continue                                             # never another site's text
        try:
            p = fetcher._cache_path(u)
            if not p.exists():
                continue
            html = json.loads(p.read_text()).get("text") or ""
        except Exception:                                        # noqa: BLE001
            continue
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "lxml")
            for t in soup(["script", "style", "noscript", "svg", "form", "nav", "footer"]):
                t.decompose()
            text = " ".join(soup.get_text(" ").split())
        except Exception:                                        # noqa: BLE001
            text = re.sub(r"<[^>]+>", " ", html)
            text = " ".join(text.split())
        if text:
            parts.append(text)
    return (" ".join(parts))[:limit]


def clean(raw: str | None) -> str:
    t = " ".join((raw or "").split()).strip().strip("'‘’")
    return t


DIRECTIONS = {"north", "south", "east", "west", "central", "greater", "inner", "outer", "uk", "england", "british",
              "britain", "united", "kingdom", "home", "counties"}


def guard(line: str, text: str, places: set[str] | None = None, firm_name: str = "") -> str | None:
    """None when the sentence may go; else why not (plain words). A capitalised word must be in their own text AND be
    a place, a direction or a word of the firm's own name - never a person's name."""
    if not line or line.upper().startswith("NONE"):
        return "no clear fact about the firm in its own text"
    if not line.startswith("I see "):
        return "doesn't start with 'I see'"
    if not line.endswith("."):
        return "not one finished sentence"
    if len(re.findall(r"[.?!](?:\s|$)", line)) != 1:
        return "more than one sentence"
    n = len(line.split())
    if n > MAX_WORDS or n < MIN_WORDS:
        return f"{n} words (5-{MAX_WORDS})"
    m = BANNED.search(line)
    if m:
        return f"not allowed in the line: '{m.group(0)}'"
    low = (text or "").lower()
    from leadbot.checker.names import place_words
    ok_words = place_words(sorted(places or ())) | DIRECTIONS | {x for x in re.split(r"[^a-z]+", (firm_name or "").lower()) if x}
    for w in re.findall(r"\b[A-Z][A-Za-z\-]+\b", line):         # every capitalised word ('I' alone isn't one)
        if not re.search(r"\b" + re.escape(w.lower()) + r"\b", low):
            return f"'{w}' is not in their own site text"
        if w.lower() not in ok_words:
            return f"'{w}' may be a person's name (only places and the firm's own name)"
    return None


def with_line(p1: str, line: str, p2: str, channel: str, limit: int, first: str | None = None) -> str | None:
    """Ray's intro + the line + the rest of Ray's message, or None when it doesn't fit / fails his phrase rules."""
    from leadbot.facts import check_form_message, check_text
    from .writer import _fit, words_before_signoff
    body = _fit(first, f"{p1} {line}", p2, channel)
    if words_before_signoff(body) > limit:
        return None
    chk = check_form_message(body) if channel == "form" else check_text(body, require_signature=False,
                                                                            max_words=limit)
    return body if chk.ok else None


def line_for(ctx, firm, llm=None, *, preview: bool = False) -> tuple[str | None, str]:
    """(sentence or None, why). Never raises: any trouble -> (None, why) and Ray's standard message goes."""
    if not preview and not enabled(ctx):
        return None, "switched off (contact_rules.ai_personal_line)"
    cap = cap_usd(ctx, preview)
    if cap <= 0:
        return None, "no budget (contact_rules.ai_line_monthly_usd is 0)"
    spent = spent_this_month(ctx.db, "ai_line_preview" if preview else None)
    if spent >= cap:
        return None, f"monthly cap reached (${spent:.2f} of ${cap:.2f})"
    llm = llm if llm is not None else getattr(ctx, "llm", None)
    if llm is None or not getattr(llm, "available", False):
        return None, "no AI configured"
    text = site_text(ctx, firm)
    if len(text) < 200:
        return None, "too little of their own site text in the cache"
    try:
        raw = llm.complete(SYSTEM, f"Firm: {firm['name']}\nTheir own website text:\n{text}", max_tokens=80,
                           purpose="ai_line_preview" if preview else "ai_line", spend_provider=PROVIDER)
    except Exception as e:                                       # noqa: BLE001
        return None, f"AI error ({type(e).__name__})"
    from leadbot.forms.wording import waf_safe
    line = waf_safe(clean(raw))
    try:
        from leadbot.checker.rules import place_names
        places = set(place_names(ctx))
    except Exception:                                            # noqa: BLE001
        places = set()
    why = guard(line, text, places, firm["name"] or "")
    return (None, why) if why else (line, "ok")


def apply(ctx, firm, p1: str, p2: str, channel: str, limit: int, llm=None,
          first: str | None = None) -> tuple[str | None, str]:
    """For writer.write_message: (body with the line, why) or (None, why) -> the caller keeps Ray's message."""
    line, why = line_for(ctx, firm, llm)
    if not line:
        return None, why
    body = with_line(p1, line, p2, channel, limit, first)
    if body is None:
        return None, "the message with the line breaks Ray's phrase rules or word limit"
    return body, "ok"


def preview(ctx, n: int = 10, llm=None) -> list[dict]:
    """Up to n real verified firms with their own site text cached: the line and the full form message (Ray's pro
    set). Nothing is stored or sent (only the AI spend row is written, under its own preview allowance)."""
    from .writer import FORM_MAX_WORDS_WITH_LINE, FORM_PRO_VARIANTS, _fit
    labels = list(FORM_PRO_VARIANTS)
    out = []
    rows = ctx.db.all("SELECT * FROM firms WHERE status='verified' AND channel IN ('form','email') AND website IS NOT NULL "
                      "ORDER BY score IS NULL, score DESC, id LIMIT 200")
    for f in rows:
        if len(out) >= n:
            break
        if len(site_text(ctx, f)) < 200:
            continue
        label = labels[len(out) % len(labels)]
        p1, p2 = FORM_PRO_VARIANTS[label]
        line, why = line_for(ctx, f, llm, preview=True)
        body = with_line(p1, line, p2, "form", FORM_MAX_WORDS_WITH_LINE) if line else None
        out.append({"firm": f["name"], "website": f["website"], "label": label, "line": line, "why": why,
                    "message": body or _fit(None, p1, p2, "form")})
        if why.startswith(("no budget", "monthly cap", "no AI")):
            break
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.outreach_mail.ai_line",
                                 description="Read-only preview of the AI opening line (nothing stored or sent).")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--n", type=int, default=10)
    a = ap.parse_args(argv)
    from leadbot.context import build_context
    ctx = build_context()
    rows = preview(ctx, max(1, min(10, a.n)))
    print(f"AI opening line - PREVIEW ONLY, nothing sent. Switch: contact_rules.ai_personal_line="
          f"{'on' if enabled(ctx) else 'OFF'}; cap ${cap_usd(ctx):.2f}/month; preview allowance "
          f"${cap_usd(ctx, True):.2f} (spent ${spent_this_month(ctx.db, 'ai_line_preview'):.3f})")
    for i, r in enumerate(rows, 1):
        print(f"\n#{i} {r['firm']} ({r['website']}) - {r['label']}")
        print(f"   line: {r['line'] or '(none: ' + r['why'] + ')'}")
        print("   " + r["message"].replace("\n", "\n   "))
    if not rows:
        print("no firm with its own site text in the cache")
    return 0


if __name__ == "__main__":
    sys.exit(main())
