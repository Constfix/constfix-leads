"""Plain wording for contact forms, so a genuine message doesn't look like an injection attempt to a website firewall
(INV4, 15 Dec 403 case: Fast To Let and Bartram Lettings answered with LiteSpeed's 403 page on the form POST).

Tested against the OWASP Core Rule Set (ModSecurity) rules that see form values (ARGS). At paranoia level 1 (the
default) our messages were clean. At level 2+ EVERY message matched rule 942521 ("SQL authentication bypass":
any ASCII apostrophe followed by a word, e.g. "I'm", "you'd", "London's") and 942511 at level 3 ('no thanks' in
single quotes). Some also matched 932200 ("24/7", "'re ... /") and 942130 ("you like a" = SQL LIKE). One critical
match is enough to block at the default anomaly threshold. After the changes below, no rule matches at any
paranoia level (tests/test_wording_waf.py keeps the rule patterns that matched).

This changes wording only: same facts, same ask, same opt-out. Nothing hides who we are, and the bot's identity,
IP and browser are unchanged.
"""
from __future__ import annotations

import re

from ..facts import OPT_OUT_LINE, SAFE_OPT_OUT

OPT_OUT_LINES = (OPT_OUT_LINE, SAFE_OPT_OUT)

_CONTRACTIONS = (
    (r"\bI'm\b", "I am"), (r"\bI've\b", "I have"), (r"\bI'll\b", "I will"), (r"\bI'd\b", "I would"),
    (r"\b([Yy])ou'd\b", r"\1ou would"), (r"\b([Yy])ou're\b", r"\1ou are"), (r"\b([Yy])ou've\b", r"\1ou have"),
    (r"\b([Yy])ou'll\b", r"\1ou will"), (r"\b([Ww])e're\b", r"\1e are"), (r"\b([Ww])e've\b", r"\1e have"),
    (r"\b([Ww])e'll\b", r"\1e will"), (r"\b([Ww])e'd\b", r"\1e would"), (r"\b([Tt])hey're\b", r"\1hey are"),
    (r"\b([Ii])t's\b", r"\1t is"), (r"\b([Tt])hat's\b", r"\1hat is"), (r"\b([Tt])here's\b", r"\1here is"),
    (r"\b([Ww])on't\b", r"\1ill not"), (r"\b([Cc])an't\b", r"\1annot"), (r"\b([Dd])on't\b", r"\1o not"),
    (r"\b([Dd])oesn't\b", r"\1oes not"), (r"\b([Dd])idn't\b", r"\1id not"), (r"\b([Ii])sn't\b", r"\1s not"),
    (r"\b([Aa])ren't\b", r"\1re not"), (r"\b([Ww])asn't\b", r"\1as not"), (r"\b([Hh])aven't\b", r"\1ave not"),
    (r"\b([Ss])houldn't\b", r"\1hould not"), (r"\b([Ww])ouldn't\b", r"\1ould not"), (r"\b([Cc])ouldn't\b", r"\1ould not"),
    (r"\b([Ll])et's\b", r"\1et us"),
)
_PHRASES = (
    (r"\b24/7\b", "round-the-clock"),
    (r"\bWould you like (a|an) ", r"Would it help to have \1 "),
    (r"\bwould you like (a|an) ", r"would it help to have \1 "),
)


def waf_safe(text: str) -> str:
    """Our form message with contractions written out, no quote marks around 'no thanks', no '24/7' and remaining
    apostrophes (possessives in a firm's own name or fact) as the typographic apostrophe."""
    t = (text or "").replace(OPT_OUT_LINE, SAFE_OPT_OUT)
    for a, b in _CONTRACTIONS + _PHRASES:
        t = re.sub(a, b, t)
    t = re.sub(r"(\w)'(\w)", "\\1\u2019\\2", t)          # Nestlet London's -> London’s
    t = re.sub(r"'([^'\n]{1,40})'", "\u2018\\1\u2019", t)   # any 'quoted words' left -> typographic quotes
    return t


def has_opt_out(body: str | None) -> bool:
    return any(x in (body or "") for x in OPT_OUT_LINES)


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DOMAIN = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:co\.uk|org\.uk|com|uk|net|org|london)\b"
                     r"(?:/\S*)?", re.I)


# Characters and token shapes a genuine repairs enquiry never needs, but which a content firewall (ModSecurity,
# Wordfence, a WAF rule) matches as SQL / script injection. Taking them OUT of our honest message is not evasion -
# the message is real and stays readable; we are only not making plain English look like an attack. (Ray 16 Dec 04:22
# Tbilisi: "enhance the firewall wordings".)
_CODEY = (
    (re.compile(r"\s*&\s*"), " and "),                 # 'Smith & Co' -> 'Smith and Co' (& reads as an entity)
    (re.compile(r'[<>{}\[\]`\\|^~]'), ""),            # angle/curly/square brackets, backtick, backslash, pipe, caret, tilde
    (re.compile(r'"([^"\n]{1,60})"'), lambda m: "\u201c" + m.group(1) + "\u201d"),  # straight double quotes -> typographic
    (re.compile(r'"'), ""),                            # a lone straight double quote
    (re.compile(r"\s*=+\s*"), " "),                    # '=' / '==' / '1=1' look-alikes
    (re.compile(r"\s*;+\s*"), ", "),                   # ';' statement-separator look-alike -> comma
    (re.compile(r"(?<!\w)-{2,}(?!\w)"), " - "),         # '--' SQL comment look-alike -> a spaced dash
    (re.compile(r"/\*|\*/"), " "),                      # '/*' '*/' comment markers
    (re.compile(r"(?i)\b(?:union\s+select|select\s+\*|drop\s+table|script\s*>|onerror\s*=)\b"), " "),
)


def _no_code_lookalikes(line: str) -> str:
    for rx, rep in _CODEY:
        line = rx.sub(rep, line)
    return line


def plain(text: str) -> str:
    """Ray (16 Dec 04:12 Tbilisi): "firewall blocking ones change their message differently and resent". The same
    message, plainer still than waf_safe: no web or email addresses in the text (they are in the form's own email /
    website boxes), no '·' or '|' separators, nothing that reads like code. Honest wording only - nothing hidden,
    nothing about who is sending changes."""
    out = []
    for line in waf_safe(text).split("\n"):
        t = _no_code_lookalikes(_DOMAIN.sub("", _EMAIL.sub("", line)))
        t = re.sub(r"\s*·\s*", ", ", t)
        t = re.sub(r"(?:,\s*){2,}", ", ", t)
        t = re.sub(r"[ \t]{2,}", " ", t).strip().lstrip(",").strip()
        if t != line.strip():              # only where an address or separator was taken out: no comma left dangling
            t = re.sub(r", Fully\b", ", fully", t.rstrip(",").strip())
        if t or not line.strip():          # keep blank lines between paragraphs; drop lines that held only addresses
            out.append(t)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


_SIGN_START = re.compile(r"^(?:Kind regards,?|Ray)$")


def minimal(text: str) -> str:
    """Second and last resend after a content firewall refused the plain version too (Ray 16 Dec 04:51: "if its
    wording issues re do the form and bypass the wording"). The same approved sentences, with only letters, digits,
    spaces and . , ? ! ' - left; the long signature becomes one line (name, company, phone - the form's own boxes carry
    the email and website). The opt-out line stays. Honest wording only."""
    lines = plain(text).split("\n")
    body: list[str] = []
    for ln in lines:
        if _SIGN_START.match(ln.strip()):
            break                                             # the signature block starts here
        body.append(ln)
    t = "\n".join(body).replace("\u2018", "").replace("\u201c", "").replace("\u201d", "")
    t = re.sub(r"\s*:\s+", " - ", t)                 # 'fire doors: one contractor' -> 'fire doors - one contractor'
    t = re.sub(r"[^A-Za-z0-9 .,?!\u2019'\-\n]", " ", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = "\n".join(x.strip() for x in t.split("\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t + "\n\nKind regards,\nRay, ConstFix Ltd, 020 3290 8568"
