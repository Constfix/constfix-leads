"""Do Certificate Transparency logs name each agent's own Fixflo / Dwellant portal? (ENH2, 16 Dec; Ray: "Fixflo
users are strong leads and go to email"). READ-ONLY check for the diagnostics channel:

    python -m leadbot.finder.portal_ct --report [--portal fixflo|dwellant|all]

Why: Fixflo customers have their own portal name (reactikservices.fixflo.com), Dwellant ones too
(boydens-secure.dwellant.com). If each portal had its own certificate, the public CT logs would list every agent on
Fixflo - a free, complete list. If the portals sit under ONE wildcard certificate (*.fixflo.com), CT names none of
them and is no use for finding Fixflo users.

What it does (nothing stored, nothing sent):
  - one request per portal domain to crt.sh's public JSON (%.fixflo.com / %.dwellant.com, all certificates, deduplicated)
    the same polite way as finder/ctlog.py (robots.txt, honest user agent, 90 s timeout, 25 MB cap); Cert Spotter's
    public API (at most CERTSPOTTER_PAGES pages) only when crt.sh can't be used;
  - names on the certificates: wildcards, Fixflo's / Dwellant's own service names, names that look like an agent's
    portal (portal_hosts.agent_sub);
  - the deciding cross-check: of the agents' portals we KNOW are real (links found on agents' own sites:
    firm_portals; portal_subs), how many does CT name at all? None of them + a wildcard = wildcard only;
  - the robots.txt answer, for our user agent, of every outside source the portal finder uses (crt.sh, Cert Spotter,
    Common Crawl's index and data hosts), so a source that has stopped for politeness shows why.
Throw-away fetcher cache, database opened read-only.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from ..portal_hosts import agent_sub, host_of

DOMAINS = {"fixflo": "fixflo.com", "dwellant": "dwellant.com"}
CRT = "https://crt.sh/?q=%25.{dom}&output=json&deduplicate=Y"
CERTSPOTTER = "https://api.certspotter.com/v1/issuances?domain={dom}&include_subdomains=true&expand=dns_names"
CERTSPOTTER_PAGES = 8
SOURCES = {"crt.sh": "https://crt.sh/?q=%25.fixflo.com&output=json",
           "Cert Spotter": "https://api.certspotter.com/v1/issuances?domain=fixflo.com",
           "Common Crawl index": "https://index.commoncrawl.org/collinfo.json",
           "Common Crawl data": "https://data.commoncrawl.org/cc-index/collections/"}
MIN_KNOWN = 3                       # known portals needed before 'none of them in CT' decides anything


# ---------------------------------------------------------------- parsing (pure)
def cert_rows(text: str | None) -> list[dict]:
    """crt.sh rows [{name_value, common_name, not_before, not_after, issuer_name}] or Cert Spotter rows
    [{dns_names, not_before, not_after}] -> [{'names': [...], 'not_before', 'not_after', 'issuer'}]."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    out = []
    for e in data if isinstance(data, list) else []:
        if not isinstance(e, dict):
            continue
        names = str(e.get("name_value") or "").split("\n") + [str(e.get("common_name") or "")]
        names += [str(n) for n in (e.get("dns_names") or [])]
        names = sorted({n.strip().lower().rstrip(".") for n in names if n and n.strip()})
        issuer = e.get("issuer_name") or ((e.get("issuer") or {}).get("name") if isinstance(e.get("issuer"), dict)
                                          else None)
        out.append({"names": names, "not_before": str(e.get("not_before") or "")[:10],
                    "not_after": str(e.get("not_after") or "")[:10], "issuer": str(issuer or "")[:120],
                    "id": e.get("id")})
    return out


def known_hosts(db, portal: str) -> set[str]:
    """Agents' portal host names we know are real: links on agents' own sites (firm_portals) + portal_subs."""
    dom = DOMAINS[portal]
    hosts: set[str] = set()
    try:
        for r in db.all("SELECT url FROM firm_portals WHERE portal=?", (portal,)):
            h = host_of(r["url"] or "")
            if h.endswith("." + dom) and agent_sub(h, portal):
                hosts.add(h)
    except Exception:                                            # noqa: BLE001 - no table yet
        pass
    try:
        for r in db.all("SELECT sub FROM portal_subs WHERE portal=?", (portal,)):
            hosts.add(f"{r['sub']}.{dom}")
    except Exception:                                            # noqa: BLE001
        pass
    return hosts


def analyse(portal: str, rows: list[dict], known: set[str], today: str | None = None) -> dict:
    """What CT says about one portal domain."""
    dom = DOMAINS[portal]
    today = today or datetime.now(timezone.utc).date().isoformat()
    names: dict[str, dict] = {}
    for r in rows:
        for n in r["names"]:
            if n != dom and not n.endswith("." + dom):
                continue
            cur = names.setdefault(n, {"current": False, "last": "", "issuer": ""})
            cur["current"] = cur["current"] or (r["not_after"] >= today if r["not_after"] else False)
            if r["not_before"] >= cur["last"]:
                cur["last"], cur["issuer"] = r["not_before"], r["issuer"]
    wild = sorted(n for n in names if n.startswith("*."))
    single = sorted(n for n in names if not n.startswith("*.") and n != dom)
    agents = [n for n in single if agent_sub(n, portal)]
    own = [n for n in single if n not in agents]
    in_ct = sorted(h for h in known if h in names)
    return {"portal": portal, "certs": len(rows), "names": len(names), "wildcards": wild,
            "wildcard_current": [w for w in wild if names[w]["current"]],
            "wildcard_issuer": next((names[w]["issuer"] for w in wild if w == f"*.{dom}"), ""),
            "own": own, "agents": agents, "agents_new": [a for a in agents if a not in known],
            "known": len(known), "known_in_ct": in_ct}


def verdict(a: dict, read_ok: bool = True) -> str:
    p = a["portal"].capitalize()
    if not read_ok:
        return f"{p}: CT could not be read this time - no answer."
    if a["known"] >= MIN_KNOWN and not a["known_in_ct"] and a["wildcards"]:
        return (f"{p}: WILDCARD ONLY - agents' portals sit under {', '.join(a['wildcards'][:3])}; CT names none of "
                f"the {a['known']} agents' portals we know are real (0 of {a['known']}). CT cannot find {p} users.")
    if a["agents"] and (a["known_in_ct"] or a["known"] < MIN_KNOWN):
        return (f"{p}: CT NAMES AGENTS' PORTALS - {len(a['agents'])} agent-like names ({len(a['agents_new'])} not "
                f"known yet), {len(a['known_in_ct'])} of the {a['known']} known ones are in CT. Worth reading daily.")
    if a["agents"]:
        return (f"{p}: MOSTLY WILDCARD - {len(a['agents'])} agent-like names in CT, but none of the {a['known']} "
                f"known portals: odd old certificates, not a list of {p} users.")
    return f"{p}: no agents' portals in CT ({a['names']} names, {len(a['wildcards'])} wildcards)."


def render(a: dict, read_from: str) -> list[str]:
    lines = [(f"{a['portal'].capitalize()} ({DOMAINS[a['portal']]}) - CT read from {read_from}: {a['certs']} "
              f"certificates, {a['names']} distinct names")]
    lines.append("  wildcards: " + (", ".join(a["wildcards"]) or "none")
                 + (f" (current: {', '.join(a['wildcard_current'])})" if a["wildcard_current"] else "")
                 + (f"; issuer {a['wildcard_issuer']}" if a["wildcard_issuer"] else ""))
    lines.append(f"  service / own names: {len(a['own'])}" + (" (" + ", ".join(a["own"][:20]) + ")" if a["own"] else ""))
    lines.append(f"  agent-like names: {len(a['agents'])}" + (" (" + ", ".join(a["agents"][:30]) + ")"
                                                              if a["agents"] else ""))
    lines.append(f"  known agents' portals (from their own sites): {a['known']}; named in CT: {len(a['known_in_ct'])}"
                 + (" (" + ", ".join(a["known_in_ct"][:10]) + ")" if a["known_in_ct"] else ""))
    return lines


# ---------------------------------------------------------------- network (read-only, polite)
def _client_ctx():
    from ..http import PoliteFetcher
    return SimpleNamespace(fetcher=PoliteFetcher(Path(tempfile.mkdtemp(prefix="portal_ct_"))))


def read_ct(cx, portal: str) -> tuple[list[dict], str]:
    """-> (rows, where from / why none). crt.sh first (ctlog's polite GET), Cert Spotter pages as the fallback."""
    from .ctlog import _http_get
    dom = DOMAINS[portal]
    status, text, err = _http_get(cx, CRT.format(dom=dom))
    if not err and status == 200:
        rows = cert_rows(text)
        if rows or text.strip() in ("[]", ""):
            return rows, "crt.sh"
        err = "not JSON (crt.sh busy?)"
    why = f"crt.sh: {err or f'HTTP {status}'}"
    rows, after = [], None
    for _ in range(CERTSPOTTER_PAGES):
        url = CERTSPOTTER.format(dom=dom) + (f"&after={after}" if after else "")
        page = cx.fetcher.get(url, use_cache=False)
        if not page.ok:
            return rows, f"{why}; Cert Spotter: {page.error or page.block_why or page.status}" + \
                (f" after {len(rows)} certificates" if rows else "")
        got = cert_rows(page.text)
        if not got:
            break
        rows += got
        after = got[-1].get("id")
        if not after:
            break
    return rows, f"Cert Spotter ({why})"


def robots_lines(cx) -> list[str]:
    """robots.txt answer for our user agent, per outside source the portal finder uses."""
    from ..http import USER_AGENT
    out = ["Outside sources' robots.txt (our user agent)"]
    for label, url in SOURCES.items():
        base = url.split("/", 3)[:3]
        robots = "/".join(base) + "/robots.txt"
        try:
            r = cx.fetcher.client.get(robots, timeout=30)
        except Exception as e:                                   # noqa: BLE001
            out.append(f"  {label}: robots.txt not readable ({type(e).__name__}) -> allowed")
            continue
        if r.status_code != 200:
            out.append(f"  {label}: no robots.txt (HTTP {r.status_code}) -> allowed")
            continue
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(r.text.splitlines())
        rules = [ln.strip() for ln in r.text.splitlines() if ln.strip() and not ln.strip().startswith("#")][:6]
        out.append(f"  {label}: {'ALLOWED' if rp.can_fetch(USER_AGENT, url) else 'DISALLOWED'} for {url}  "
                   f"[{' | '.join(rules)[:200]}]")
    return out


def report(db, portals: list[str], cx=None, robots: bool = True) -> str:
    cx = cx or _client_ctx()
    lines = ["Certificate Transparency: do the logs name each agent's repair portal? (read-only)"]
    verdicts = []
    for p in portals:
        rows, src = read_ct(cx, p)
        a = analyse(p, rows, known_hosts(db, p))
        lines += render(a, src)
        verdicts.append(verdict(a, read_ok=bool(rows)))
    lines.append("Verdict")
    lines += ["  " + v for v in verdicts]
    if robots:
        lines += robots_lines(cx)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.portal_ct",
                                 description="Read-only: does CT name agents' Fixflo / Dwellant portals?")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--portal", choices=("fixflo", "dwellant", "all"), default="all")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(Path(a.db) if a.db else load_settings().db_path)
    print(report(db, list(DOMAINS) if a.portal == "all" else [a.portal]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
