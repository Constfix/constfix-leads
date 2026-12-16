"""Tenants' / residents' repair-reporting portals (agent 5, 16 Dec; Ray 00:15: "find all the leads that use Fixflo,
those will be strong leads").

A managing or letting agent that runs one of these portals manages repairs actively and hands the jobs to outside
contractors. Two uses, both through this module:
  - lead signal: a firm whose own website links to (or embeds) one of these portals is tagged (firm_portals table)
    and goes first in the forms queue;
  - safety: the portal is the TENANTS' repair-reporting system (residents raise their own repairs there). It is
    never a place for our message - the same rule as the residents' repair forms the bot never uses. We contact
    the agent only through the contact form on the agent's OWN website (checker, live inspection and the send gate
    all refuse a form on these hosts).

Only hosts confirmed from real pages are listed; nothing is guessed (docs/IDEAS_CHANNELS.md §4):
  fixflo    - Fixflo says each property manager has its own Fixflo site, found by searching "<agent name> Fixflo";
              agents' portals are <agent>.fixflo.com (Certificate Transparency lists them: finder/portal_users.py)
  dwellant  - Dwellant (Codwellers.com Ltd) gives each managing agent a branded resident portal on dwellant.com,
              and sends works orders to the agents' contractors through it
No other libraries: imported by the checker, the forms lane and the send gate.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

PORTALS: dict[str, re.Pattern] = {
    "fixflo": re.compile(r"(?:^|\.)fixflo\.com$", re.I),
    "dwellant": re.compile(r"(?:^|\.)dwellant\.com$", re.I),
}
# Certificate names that are Fixflo's own services, not an agent's portal
GENERIC_SUB = re.compile(
    r"^(?:www\d*|api\d*|apps?|help|support|status|mail|email|e?mail\d*|smtp|imap|pop|mx\d*|ftp|sftp|vpn|remote|owa|"
    r"autodiscover|m|mobile|web|sites?|portal|secure|docs|blog|news|cdn\d*|static|assets|images?|img|media|files?|uploads?|"
    r"auth|login|sso|id|identity|accounts?|admin|dashboard|academy|partners?|marketplace|contractors?|go|info|links?|"
    r"track(?:ing)?|careers|jobs|shop|store|events?|webinars?|resources|community|insights|integrations?|"
    r"developers?|crm|hr|surveys?|tickets?|feedback|analytics|metrics|monitor(?:ing)?|grafana|sentry|internal|"
    r"intranet|cloud|data|git|jira|confluence|wiki|uk|us|eu|au|nz|ie|global|block|lettings|hq|corp|calendar|"
    r"meet|video|survey|pay|payments?|billing|invoices?|reports?|search|ws|socket|push|events|hooks?|webhooks?)$",
    re.I)
# Fixflo's own products / help sites seen in CT (15 Dec, Cert Spotter): help, contractor-help, landlord-help, status,
# blog, letflo, www, wwwtest, info, api-docs, arthur-staging, sales; wildcards *.fixflo.com, *.dev/.test/.branch
SERVICE_TOKENS = {"help", "docs", "api", "status", "letflo", "sales", "info", "branch", "dev", "test", "staging",
                  "uat", "demo", "sandbox", "qa", "preview", "beta", "alpha", "admin", "internal"}
TEST_SUB = re.compile(r"(?:^|[-_])(?:test\w*|staging|stage|stg|uat|dev\w*|demo\w*|sandbox|qa|preview|beta|alpha|old|"
                      r"legacy|training|trial|temp|tmp|example|sample)(?:[-_\d]|$)", re.I)


def host_of(url_or_host: str | None) -> str:
    s = (url_or_host or "").strip()
    if "//" in s:
        return (urlparse(s).hostname or "").lower()
    return s.split("/")[0].split(":")[0].lower()


def portal_of(url_or_host: str | None) -> str | None:
    """'fixflo' / 'dwellant' when the URL (or host) is on a repair-reporting portal, else None."""
    h = host_of(url_or_host)
    if not h:
        return None
    for name, rx in PORTALS.items():
        if rx.search(h):
            return name
    return None


def agent_sub(host: str, portal: str = "fixflo") -> str | None:
    """'acme' for 'acme.fixflo.com' when it looks like an agent's portal (one label, not Fixflo's own service or a
    test / staging name); None otherwise. Wildcards and deeper names are not agents' portals."""
    h = host_of(host).strip(".").removeprefix("*.")
    suffix = {"fixflo": ".fixflo.com", "dwellant": ".dwellant.com"}[portal]
    if not h.endswith(suffix):
        return None
    sub = h[: -len(suffix)]
    if not sub or "." in sub or "*" in sub or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", sub):
        return None
    if GENERIC_SUB.match(sub) or TEST_SUB.search(sub) or sub.startswith("www"):
        return None
    if any(t in SERVICE_TOKENS for t in re.split(r"[-_]", sub) if t):
        return None                     # contractor-help, landlord-help, api-docs, arthur-staging...
    return sub


def tag(db, firm_id: int, portal: str, url: str | None, how: str) -> bool:
    """Record that a firm uses a repair portal (first sighting kept; 'site' evidence also kept next to 'ct').
    -> True when the tag is new."""
    if db.one("SELECT 1 FROM firm_portals WHERE firm_id=? AND portal=?", (firm_id, portal)):
        db.execute("UPDATE firm_portals SET seen_at=datetime('now'), how=CASE WHEN instr(how, ?) THEN how "
                   "ELSE how || '+' || ? END WHERE firm_id=? AND portal=?", (how, how, firm_id, portal))
        return False
    db.execute("INSERT OR IGNORE INTO firm_portals(firm_id, portal, url, how) VALUES (?,?,?,?)",
               (firm_id, portal, (url or "")[:300], how))
    return True


def tags_of(db, firm_id: int) -> dict[str, str]:
    """{portal: how} for one firm."""
    return {r["portal"]: r["how"] for r in db.all("SELECT portal, how FROM firm_portals WHERE firm_id=?", (firm_id,))}
