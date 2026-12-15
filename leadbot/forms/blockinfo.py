"""What refused our form? A short, redacted description of a 4xx/5xx answer to the form POST (INV4, 15 Dec 403 case).

proof.NetLog (INV1's file) calls describe() for a refused form request, so the proof records who answered and why,
for example 'LiteSpeed 403: "Access to this resource on the server is denied!"' or 'Cloudflare challenge (cf-ray)'.
It never stores our own message, form values, cookies or full bodies. The result is at most 160 characters.

Classes (what Ray / the bot should do):
  bot_block   - the site or its CDN blocks automated visitors (Cloudflare challenge / 1020, Imunify360, Sucuri bad
                bot, Wordfence 'access limited', 429). The site chose this: no user-agent / IP / fingerprint
                changes. The form goes to Ray's by-hand list.
  waf_rule    - a firewall rule matched the request content (ModSecurity 'Not Acceptable', Wordfence 'potentially
                unsafe operation'). Check the wording (docs/investigation): a genuine message must not look like an
                injection. One retry only after a wording change, never with changed identity.
  server_rule - a plain server 403 (LiteSpeed / Apache / nginx default page): a ModSecurity rule, an .htaccess
                rule or a bot rule, which can't be told apart from outside. Treated like bot_block (Ray's list)
                unless the same wording is shown to be the trigger.
  site_config - the site's own setup refuses everyone: WordPress REST API locked down (rest_cannot_access /
                rest_login_required / rest_forbidden), wrong route (rest_no_route, 404), stale page cache
                (rest_cookie_invalid_nonce: one retry on a freshly loaded page).
  site_error  - 409 / 5xx: their server broke while handling it.
  unknown     - none of the above.
"""
from __future__ import annotations

import html as _html
import json
import re

MAX = 160

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_TAGS = re.compile(r"<[^>]+>")


def _clean(s: str, n: int = 70) -> str:
    s = _html.unescape(_TAGS.sub(" ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n]


def _no_echo(s: str, echo: str) -> str:
    """Drop anything that repeats what we typed (a site may echo the request back)."""
    if not s or not echo:
        return s
    low = " ".join(echo.lower().split())
    probe = " ".join(s.lower().split())
    if probe[:25] in low or any(w in low for w in re.findall(r"\S{12,}", probe)):
        return ""
    return s


def _h(headers: dict | None, k: str) -> str:
    if not headers:
        return ""
    for hk, v in headers.items():
        if hk.lower() == k:
            return str(v)
    return ""


def describe(status: int, headers: dict | None, body: str | None, echo: str = "") -> dict:
    """-> {'cls': one of the classes above, 'who': short source, 'note': <=160 chars for proof_net}."""
    b = (body or "")[:60_000]
    low = b.lower()
    server = _h(headers, "server").lower()
    words = _no_echo(_clean((_TITLE.search(b) or _H1.search(b) or [None, ""])[1]) if b else "", echo)

    def out(cls: str, who: str, why: str = "") -> dict:
        w = f'"{words}"' if words and words.lower() not in why.lower() else ""
        note = f"{who} {status}" + (f": {why}" if why else "") + (f" {w}" if w else "")
        return {"cls": cls, "who": who, "note": note.strip()[:MAX]}

    # JSON answers (WordPress REST and form services)
    d = None
    if b.lstrip()[:1] in ("{", "["):
        try:
            d = json.loads(b)
        except ValueError:
            d = None
    if isinstance(d, dict):
        code = str(d.get("code") or "")
        if code == "rest_cookie_invalid_nonce":
            return out("site_config", "WordPress REST", "stale page/nonce (rest_cookie_invalid_nonce)")
        if code in ("rest_cannot_access", "rest_login_required", "rest_forbidden", "rest_disabled",
                    "rest_not_logged_in", "rest_authentication_required"):
            return out("site_config", "WordPress REST", f"REST API locked down on their site ({code})")
        if code == "rest_no_route":
            return out("site_config", "WordPress REST", "form route missing (rest_no_route)")
        if code:
            return out("unknown", "JSON answer", re.sub(r"[^\w.-]", "", code)[:40])

    cf = bool(_h(headers, "cf-ray")) or server == "cloudflare"
    if cf or "cloudflare" in low[:20_000]:
        if _h(headers, "cf-mitigated") == "challenge" or re.search(r"just a moment|verify you are human|cf-chl|"
                                                                    r"challenge-platform|performing security verification", low):
            return out("bot_block", "Cloudflare", "bot challenge")
        if re.search(r"error(?:\s+code)?\s*:?\s*1020\b", low):
            return out("bot_block", "Cloudflare", "firewall rule 1020 (site owner's rule)")
        if cf and status in (403, 429):
            return out("bot_block", "Cloudflare", "blocked")
    if "imunify360" in low or "imunify" in server:
        return out("bot_block", "Imunify360", "server bot protection")
    if "sucuri" in low[:20_000] or _h(headers, "x-sucuri-id"):
        return out("bot_block" if re.search(r"bad bot|blocked because|access denied", low) else "waf_rule",
                   "Sucuri firewall")
    if "wordfence" in low:
        if "potentially unsafe operation" in low:
            return out("waf_rule", "Wordfence", "firewall rule matched the request content")
        return out("bot_block", "Wordfence", "access limited by the site's security plugin")
    if "mod_security" in low or "modsecurity" in low or (status == 406 and "not acceptable" in low):
        return out("waf_rule", "ModSecurity", "firewall rule matched the request")
    if status == 429:
        return out("bot_block", "rate limit", "too many requests")
    if status in (409,) or status >= 500:
        return out("site_error", server.split("/")[0] or "server", "their server failed")
    if "litespeed" in server or _h(headers, "x-litespeed-cache") or "litespeed" in low[:20_000] or \
            "access to this resource on the server is denied" in low:
        return out("server_rule", "LiteSpeed", "server rule (ModSecurity / .htaccess / bot rule)")
    if status == 403:
        who = server.split("/")[0] if server else "server"
        return out("server_rule", who or "server", "plain 403")
    if status == 404:
        return out("site_config", server.split("/")[0] or "server", "form address not found")
    return out("unknown", server.split("/")[0] or "server")
