"""A named person's address the firm PUBLISHES on its own team page (ENH2, 16 Dec; coordinator).

Why: strong block managers (Pineflat 13 RMCs, Aston Pearl ~500 homes, IDM 9, Besmove ~200 blocks, Brian Paul 10,
Twenty20 ~20 blocks ...) wait in the email lane because their only known address is a general inbox (info@ / hello@)
and sales@ sends at most 13 general-inbox emails a day (email.sales_mailbox.max_generic_share). The checker reads
home / contact / about pages; a firm's people are usually on 'Meet the team' / 'Our people' / 'Who we are'.

What it does, for email-lane firms whose live addresses are all general inboxes (best firms first, the email order):
  - ONE extra page of the firm's OWN site: the best 'team / people / staff / directors / who we are' link on its home
    page (else 'about' / 'block management'), through the polite fetcher (robots.txt, honest user agent, per-host
    delay, cache). GET only; no forms, no log-ins, no guessing addresses, no third-party look-ups, no LinkedIn;
  - addresses the page itself publishes (mailto links, Cloudflare-protected links, visible text, schema.org Person
    'email'), on the firm's own domain, not a general / branch / department inbox, and only when the page shows that
    person's name next to it (rules.first_name_for: 'Jane Smith' for jane@ / jane.smith@) or in a Person entry;
  - roles preferred: property / block / estate manager, director, head of, new business, partner, operations ...;
  - stored as contacts (source own_site, published on own site, seen now, MX copied from the firm's other address or
    looked up) -> the address rules and every email-lane rule apply as before. Queue order, wording, caps untouched.
Each firm once per LOOK_DAYS (kv team_look:<id>). Switch: limits checker.team_page {on, per_run} + the app's
Settings ('Leads': 'Find named addresses on team pages'); OFF until the read-only measure has been read.
Read-only measure (diagnostics allowlist): python -m leadbot.checker.team_page --report [--limit 50]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

LOOK_DAYS = 90
PER_RUN = 30
TEAM_RANKS = (
    re.compile(r"(?i)(?:meet[\s_-]*(?:the|our)[\s_-]*team|our[\s_-]*(?:team|people|staff|directors)|the[\s_-]*team|"
               r"(?:^|/)(?:team|people|staff|directors|management-team|key-contacts)(?:/|\.html?|$)|who[\s_-]*we[\s_-]*are|"
               r"meet[\s_-]*us|(?:^|\s)team(?:\s|$)|(?:^|\s)people(?:\s|$)|(?:^|\s)staff(?:\s|$))"),
    re.compile(r"(?i)(?:about[\s_-]*(?:us)?|block[\s_-]*management|property[\s_-]*management|contact[\s_-]*us?)"),
)
NOT_LINK = re.compile(r"(?i)\.(?:pdf|docx?|jpe?g|png|zip)$|careers|vacanc|jobs?\b|blog|news|login|portal|tenant[s]?-?login")
ROLE = re.compile(r"(?i)\b(?:(?:senior |associate )?(?:property|block|estate|portfolio|lettings|residential|asset) "
                  r"manager|managing director|director|head of (?:property|block|estate|lettings|management)|"
                  r"new business|business development|partner|operations (?:manager|director)|principal|founder|owner)")


def _cfg(ctx) -> dict:
    """limits checker.team_page {on, per_run} (also in the app's Settings, 'Leads')."""
    try:
        return ctx.limits.get("checker", "team_page", default={}) or {}
    except Exception:                                            # noqa: BLE001
        return {}


def team_link(html: str | None, base: str, domains: set[str]) -> str | None:
    """The best same-site team / people page linked from the home page."""
    from urllib.parse import urljoin

    from .site import _same_site
    best: tuple[int, int, str] | None = None
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        href = a["href"].strip()
        url = urljoin(base, href).split("#")[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or p.path in ("", "/") or not _same_site(url, domains) \
                or NOT_LINK.search(p.path):
            continue
        label = f"{p.path} {' '.join(a.get_text(' ').split())}"
        rank = next((i for i, rx in enumerate(TEAM_RANKS) if rx.search(label)), None)
        if rank is not None and (best is None or (rank, len(url)) < best[:2]):
            best = (rank, len(url), url)
    return best[2] if best else None


def _ld_people(html: str) -> list[tuple[str, str, str]]:
    """schema.org Person entries with an email: [(email, name, job title)]."""
    out = []
    for s in BeautifulSoup(html or "", "lxml").find_all("script", attrs={"type": re.compile(r"ld\+json", re.IGNORECASE)})[:10]:
        try:
            stack = [json.loads(s.string or s.get_text() or "")]
        except ValueError:
            continue
        seen = 0
        while stack and seen < 400:
            d = stack.pop()
            seen += 1
            if isinstance(d, list):
                stack.extend(d[:80])
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("@type")
            if "person" in [str(x).lower() for x in (t if isinstance(t, list) else [t])] and d.get("email"):
                out.append((str(d["email"]).replace("mailto:", "").strip().lower(), str(d.get("name") or ""),
                            str(d.get("jobTitle") or "")))
            stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return out


def named_addresses(html: str, url: str, domains: set[str], places=()) -> list[dict]:
    """[{email, first_name, role}] the page publishes for named people, best role first."""
    from . import rules
    from .site import Site, _parse
    site = Site(domain=next(iter(domains)), domains=set(domains))
    try:
        page = _parse(site, url, html, "team")
    except Exception:                                            # noqa: BLE001 - an odd page: nothing found
        return []
    text = page.scan or page.text or ""
    found: dict[str, dict] = {}
    for e in list(site.emails) + [p[0] for p in _ld_people(html)]:
        e = e.strip().lower()
        if rules.email_class(e, site.domains) != "own" or rules.is_generic(e) or rules.branch_inbox(e, places):
            continue
        first = rules.first_name_for(e, text)
        ld = next((p for p in _ld_people(html) if p[0] == e), None)
        if not first and ld and ld[1]:
            first = ld[1].split()[0].capitalize()
        if not first or not rules.person_first_name(first, e, places):
            continue
        role = ""
        m = re.search(r"\b" + re.escape(first) + r"\b", text)
        if ld and ld[2]:
            role = ld[2][:80]
        elif m:
            near = text[max(0, m.start() - 120): m.end() + 160]
            r = ROLE.search(near)
            role = r.group(0)[:80] if r else ""
        found.setdefault(e, {"email": e, "first_name": first, "role": role})
    return sorted(found.values(), key=lambda d: (not d["role"], d["email"]))


def candidates(ctx, limit: int, since_days: int = LOOK_DAYS, include_looked: bool = False) -> list:
    """Email-lane firms whose live addresses are all general / branch inboxes, best firms first."""
    from leadbot.outreach_mail.common import sentlike
    from leadbot.outreach_mail.sender import EMAIL_RANK

    from .rules import person_first_name, place_names
    try:
        places = place_names(ctx)
    except Exception:                                            # noqa: BLE001
        places = ()
    st = sentlike(ctx)
    since = (ctx.now().date() - timedelta(days=since_days)).isoformat()
    rows = ctx.db.all(
        "SELECT f.* FROM firms f WHERE f.status IN ('verified','contacted') AND f.channel='email' "
        f"AND NOT EXISTS (SELECT 1 FROM messages x WHERE x.firm_id=f.id AND x.channel='email' AND x.status IN "
        f"({','.join('?' * len(st))})) "
        + ("" if include_looked else "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='team_look:'||f.id AND kv.value >= ?) ")
        + f"ORDER BY {EMAIL_RANK} DESC, f.id LIMIT ?",
        (*st, *(() if include_looked else (since,)), int(limit) * 4))
    out = []
    for f in rows:
        cs = ctx.db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0", (f["id"],))
        if cs and not any(person_first_name(c["first_name"], c["email"], places) for c in cs):
            out.append(f)
        if len(out) >= limit:
            break
    return out


def look(ctx, f, fetcher=None) -> dict:
    """One firm: its team page -> named addresses (nothing stored)."""
    from ..db import norm_domain
    from .rules import place_names
    fetcher = fetcher or ctx.fetcher
    start = f["website"] if str(f["website"] or "").startswith("http") else f"https://{f['domain']}/"
    home = fetcher.get(start)
    if not home.ok:
        return {"page": None, "found": [], "why": f"home page not loading ({home.error or home.status})"}
    doms = {f["domain"], norm_domain(home.final_url or start) or f["domain"]}
    url = team_link(home.text, home.final_url or start, doms)
    if not url:
        return {"page": None, "found": [], "why": "no team / people page linked from the home page"}
    page = fetcher.get(url)
    if not page.ok:
        return {"page": url, "found": [], "why": f"team page not loading ({page.error or page.status})"}
    try:
        places = place_names(ctx)
    except Exception:                                            # noqa: BLE001
        places = ()
    found = named_addresses(page.text, page.final_url or url, doms, places)
    return {"page": page.final_url or url, "found": found, "why": None if found else "no named address on it"}


def _mx_for(ctx, fid: int, email: str) -> int | None:
    dom = email.split("@")[1]
    r = ctx.db.one("SELECT mx_ok FROM contacts WHERE firm_id=? AND email LIKE ? AND mx_ok IS NOT NULL LIMIT 1",
                   (fid, f"%@{dom}"))
    if r:
        return r["mx_ok"]
    from . import apis
    ok = apis.mx_lookup(dom)
    return None if ok is None else int(ok)


def run(ctx, limit: int | None = None) -> dict:
    """The job (find lane, hourly): stores the named addresses found. Off unless switched on."""
    from .check import _store
    cfg = _cfg(ctx)
    out = {"looked": 0, "firms_found": 0, "stored": 0}
    if cfg.get("on", False) is not True or getattr(ctx, "paused", False):
        return {**out, "off": True}
    today = ctx.now().date().isoformat()
    for f in candidates(ctx, int(limit or cfg.get("per_run", PER_RUN))):
        if getattr(ctx, "paused", False):
            break
        ctx.db.kv_set(f"team_look:{f['id']}", today)
        out["looked"] += 1
        res = look(ctx, f)
        if not res["found"]:
            continue
        out["firms_found"] += 1
        for d in res["found"][:3]:
            if ctx.db.one("SELECT 1 FROM contacts WHERE email=?", (d["email"],)):
                continue
            _store(ctx.db, f["id"], d["email"], res["page"], "own_site", True, d["first_name"], d["role"] or None)
            ctx.db.execute("UPDATE contacts SET mx_ok=? WHERE email=?", (_mx_for(ctx, f["id"], d["email"]), d["email"]))
            out["stored"] += 1
        ctx.db.log_event("team_page_contacts", f["id"], "checker",
                         {"page": res["page"][:200], "people": [d["email"].split("@")[0] + "@…" for d in res["found"][:3]],
                          "roles": [d["role"] for d in res["found"][:3]]})
    return out


def report(ctx, limit: int = 50) -> str:
    from leadbot.http import PoliteFetcher
    fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="team_page_")))
    rows = candidates(ctx, limit, include_looked=True)
    lines = [(f"Named addresses on the firms' own team pages (read-only; {len(rows)} email-lane firms with only "
              "general inboxes, best first)")]
    got = role = 0
    for f in rows:
        res = look(ctx, f, fetcher)
        got += bool(res["found"])
        role += any(d["role"] for d in res["found"])
        lines.append(f"  #{f['id']} {(f['name'] or '')[:34]} ({f['domain']}): "
                     + (", ".join(f"{d['email']} ({d['first_name']}{', ' + d['role'] if d['role'] else ''})"
                                  for d in res["found"][:3]) + f" - {res['page']}" if res["found"] else res["why"]))
    lines.insert(1, f"  -> {got} of {len(rows)} get a named address ({role} with a role: manager / director / new "
                    "business ...)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.team_page")
    ap.add_argument("--report", action="store_true", help="read-only measure (the default)")
    ap.add_argument("--limit", type=int, default=50)
    a = ap.parse_args(argv)
    from leadbot.outreach_mail.address_rules import _ro_ctx
    print(report(_ro_ctx(), min(max(a.limit, 1), 80)))      # read-only DB; places: the built-in list only
    return 0


if __name__ == "__main__":
    sys.exit(main())
