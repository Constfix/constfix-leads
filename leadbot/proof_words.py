"""Form proof in plain words (no browser, no database): the dashboard, Telegram and the audit share these.

Levels, best first: email > server > page > unconfirmed > failed (see leadbot/forms/proof.py)."""
from __future__ import annotations

import re

LEVELS = ("email", "server", "page", "unconfirmed", "failed")
RANK = {"email": 4, "server": 3, "page": 2, "unconfirmed": 1, "failed": 0}


def _short(s, n: int = 60) -> str:
    return " ".join(str(s or "").split())[:n]


OLD_UNCONF = ("no success message", "result unknown")     # builds before 15 Dec: 'failed' + these = probably sent
BY_RAY = re.compile(r"^(?:sent by hand by ray|submitted by ray)", re.I)


def level_of(status: str | None, reason: str | None, proof_level: str | None = None) -> str | None:
    """The proof level of a form message; older rows (before proof_level existed) are read from status/reason."""
    if proof_level in RANK:
        return proof_level
    r = reason or ""
    if status == "sent":           # BUG1: a send Ray made himself is no thank-you the bot saw
        return "unconfirmed" if r.startswith("sent_unconfirmed") or BY_RAY.search(r) else "page"
    if status == "failed":
        return "unconfirmed" if r.startswith(OLD_UNCONF) else "failed"
    return None


def caption(level: str | None, text: str | None, net: str | None, reason: str | None = None) -> tuple[str, str]:
    """-> (tone good|warn|bad|none, one line for Ray under the proof picture)."""
    t = _short(text, 120)
    n = net or ""
    if level == "email":
        m = re.match(r"email: ([^;']+?)(?: '([^']*)')?(?:;|$)", n)
        who = f" from {m.group(1).strip()}" if m else ""
        return "good", f"Confirmed by email{who}" + (f" · site said '{t}'" if t else "")
    via = carrier_words(n)
    if level == "server":
        srv = next((p.strip() for p in n.split(";") if re.search(r"mail_sent|success|accepted|said OK", p)
                    and not p.strip().startswith("carrier:")), "")
        extra = f" · {via}" if via and not (srv and via.split(" (")[0].split()[-1].lower() in srv.lower()) else ""
        if t:
            return "good", f"Site confirmed: '{t}'" + (f" · server accepted ({srv})" if srv else "") + extra
        return "good", f"Server accepted ({srv or 'the form plugin said it was sent'})" + extra
    if level == "page":
        return "good", (f"Site confirmed: '{t}'" if t else "Thank-you page" if via else "Site showed a thank-you") + \
            (f" · {via}" if via else "")
    if level == "unconfirmed" and BY_RAY.search(reason or ""):      # BUG1: Ray's own sends have no bot proof at all
        return "none", "Sent by hand by Ray - the bot has no proof picture for it"
    if level == "unconfirmed" and n.startswith("rejudged:"):        # BUG1: a stored proof re-judged with today's rules
        why = re.match(r"rejudged: ([^;]*)", n).group(1).strip()
        return "warn", (f"Site showed '{t}', but " if t else "Re-checked: ") + why
    if level == "unconfirmed" and n.startswith("carrier: none"):    # BUG1: a thank-you, but nothing took our message
        return "warn", (f"Site showed '{t}'" if t else "Site showed a thank-you") + \
            ", but no request carried our message – not sure it arrived"
    if level == "unconfirmed":
        why = re.sub(r"^sent_unconfirmed:\s*", "", reason or "")
        why = re.sub(r",?\s*no confirmation and no error", "", why).strip(" ,;")
        return "warn", "No thank-you shown" + (f" – {why}" if why else "") + ", may not have arrived"
    if level == "failed":
        r = reason or ""
        if r.startswith("their site had an error (HTTP 5"):       # their server crashed: unknown, not a 'no'
            return "warn", "Not sure it arrived: " + _short(r, 140)
        if r.startswith(("their website's email is broken", "their site's firewall", "their page had gone stale",
                         "their form refused it again", "their site had an error again", "their page never sent it")):
            return "bad", "Didn't go: " + _short(r, 160)
        return "bad", "Didn't go: " + (_short(r, 120) or "the site showed an error")
    return "none", ""


def _norm(s: str) -> str:
    return " ".join(str(s or "").lower().split()).strip(" .;·-")


def join_reasons(*parts, sep: str = "; ") -> str:
    """Reason parts said once each (BUG 16 Dec: Ray saw "the site's server refused it (Contact Form 7, HTTP 404) the
    site's server refused it (Contact Form 7, HTTP 404)" - the reason and the network note were the same sentence).
    A part already said, or contained in one already said, is left out; empty parts are skipped."""
    out: list[str] = []
    for p in parts:
        p = " ".join(str(p or "").split())
        if not p:
            continue
        n = _norm(p)
        if any(n == _norm(o) or n in _norm(o) for o in out):
            continue
        out = [o for o in out if _norm(o) not in n] + [p]     # a longer part that holds an earlier one replaces it
    return sep.join(out)


def dedupe_reason(text: str | None) -> str:
    """A stored reason with a phrase said twice ('X X', 'X; X', 'X · X') said once. Nothing else changes."""
    s = " ".join(str(text or "").split())
    if not s:
        return ""
    for sep in ("; ", " · ", " | "):
        if sep in s:
            s = join_reasons(*s.split(sep), sep=sep)
    n = len(s)
    if n % 2 == 1 and s[n // 2] == " " and s[: n // 2] == s[n // 2 + 1:]:
        return s[: n // 2]
    return s


def carrier_words(net: str | None) -> str:
    """BUG1: 'sent to their site (HTTP 200)' / 'via Formspree (HTTP 200)' from proof_net's 'carrier: ...' part."""
    m = re.match(r"carrier: ([^;(]+?)\s*\(([^)]*)\)", (net or "").strip())
    if not m or m.group(1).strip() in ("none", "unknown"):
        return ""
    who, how = m.group(1).strip(), m.group(2).strip()
    return (f"sent to their site ({how})" if who == "their site" else f"via {who} ({how})")


ICON = {"email": "✉️", "server": "✅", "page": "✅", "unconfirmed": "🟡", "failed": "❌"}


# Ray (16 Dec): the red 'failed' count shows only what the BOT got wrong. Their side: their mail / endpoint is broken,
# their firewall or a form service turned the bot away (-> his send-by-hand list), a hidden human check (-> his CAPTCHA
# queue), their server crashed, their form isn't connected to anything. Everything else is ours to fix.
THEIRS = re.compile(r"their\s+(?:site|form|page|server|website|app\b)|own\s+email\s+is\s+broken|email\s+is\s+broken|smtp|"
                    r"mail_failed|phpmailer|mail\s+sending\s+is\s+not|firewall|turned\s+the\s+(?:form|bot)\s+away|"
                    r"server\s+refused\s+it\s+\(http\s+40[34]|service\s+refused|http\s+(?:403|404|406|409|429|5\d\d)|"
                    r"captcha|confirm\s+you(?:'|’)?re\s+human|human\s+check|isn't\s+connected|only\s+opens\s+an\s+email|"
                    r"cloudflare|imunify|sucuri|wordfence|litespeed|modsecurity|bot_block|server_rule|site_error|"
                    r"something\s+went\s+wrong.*e-?mail|please\s+e-?mail", re.I)


# BUG1 (live 16 Dec #444 'Internal Server Error' page, #472 'A PHP Error was encountered ... mail()', #440 'There was
# an error sending your message', #429 HTTP 410): their site's own breakage, read as the bot's fault
THEIRS_MORE = re.compile(r"a\s+php\s+error|php\s+(?:warning|notice|fatal)|fatal\s+error|\bmail\(\)|"
                         r"error\s+(?:sending|trying\s+to\s+send)\s+(?:your|the)\s+(?:message|e-?mail|enquiry|form)|"
                         r"http\s+(?:405|410)|their\s+form\s+service", re.I)    # 405/410: their form isn't wired up


def side(reason: str | None) -> str:
    """'theirs' | 'ours' for a failed form (blocked_reason). Same rules as the nightly failure report
    (leadbot.tools.failure_report: its 'their side' groups), so the dashboard's red count and the report agree."""
    r = reason or ""
    if THEIRS.search(r) or THEIRS_MORE.search(r):
        return "theirs"
    try:
        from leadbot.tools.failure_report import classify
        c = classify(r)
    except Exception:
        c = None
    return "theirs" if c and c[2] == "their" else "ours"
