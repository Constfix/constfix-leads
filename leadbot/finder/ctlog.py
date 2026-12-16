"""New-website feed from Certificate Transparency (agent 10, idea #3 in docs/IDEAS_ROUND3.md).

Every HTTPS certificate is published in public Certificate Transparency logs, and free certificates renew about every
90 days. crt.sh (a free community search over those logs, JSON output) lists the domain names on them, so a search for
names containing 'lettings', 'blockmanagement', 'propertymanagement' and similar words lists nearly every live site
with those words - website included, no guessing, no paid search. A domain first seen in the last 30 days is usually a
brand-new firm (its new contact form rarely has a CAPTCHA yet).

How it runs (job 'ctlog', every 6 h, find lane):
  - one keyword per run, round-robin (a backfill of all keywords takes about 3 days);
  - one request at a time, at least 2 minutes apart, 90 s timeout, 25 MB cap, robots.txt respected, honest user
    agent; crt.sh slow or down (timeout, 429, 5xx) -> nothing stored, backs off 1 h (doubling, at most 12 h), never
    an error;
  - only certificates newer than the last one read for that keyword are new (kv ctlog_maxid:<keyword>);
  - domains: wildcards, e-mail rows, www./mail. prefixes dropped; reduced to the registrable domain; .co.uk, .org.uk,
    .uk, .london and .com only (.com only for a strong keyword); a tunable blocklist (holiday lets, overseas, cars,
    recruitment, cleaning...); already a firm, suppressed or in contact history -> skipped (Store.domain_new);
  - every domain kept is remembered in table ctlog_domains (deduped across runs) and handed to the finder in batches
    (finder.ctlog.add_per_run, 60), so a backfill of a few thousand never floods the checker queue;
  - the finder adds them as source 'ctlog' with a placeholder name; the checker does the usual checks (corporate
    only, area, segment, do-not-contact, form) and replaces the name from the site or Companies House.
The supply autopilot hands over an extra batch when it is short of firms, and runs the next keyword early when it is
well behind (still inside the 2-minute spacing and any back-off).

Read-only report (diagnostics allowlist):  python -m leadbot.finder.ctlog --report
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

CRT = "https://crt.sh/?q={q}&output=json&exclude=expired&deduplicate=Y"
TIMEOUT_S = 90.0
MAX_BYTES = 25_000_000
MIN_GAP_S = 120
BACKOFF_FIRST_S = 3600
BACKOFF_MAX_S = 12 * 3600
ADD_PER_RUN = 60
FRESH_DAYS = 30
SOURCE = "ctlog"

KEYWORDS = ["lettings", "letting", "blockmanagement", "propertymanagement", "estatemanagement", "managingagent",
            "managingagents", "residentialmanagement", "leasehold", "propertyservices", "blockmanagers",
            "propertymanagers", "residential", "estates"]
# A .com domain is kept only for these (the rest are too often overseas or unrelated).
STRONG = ("lettings", "blockmanagement", "propertymanagement", "estatemanagement", "managingagent",
          "residentialmanagement", "blockmanagers", "propertymanagers")
# Skipped words in domain names. BLOCK_PARTS also match inside glued labels ('londonholidaylettings'); BLOCK_WORDS
# only as a separate word ('cars-lettings', not 'carshalton'). Serviced, short-let and student operators are NOT
# blocked: they are target segments (the checker and firm_types decide).
BLOCK_PARTS = ("holiday", "spain", "portugal", "algarve", "dubai", "cyprus", "florida", "marbella", "tenerife",
               "lanzarote", "recruit", "staffing", "cleaning", "cleaners", "removal", "caravan", "scotland",
               "glasgow", "edinburgh", "aberdeen", "dundee", "belfast", "cardiff", "swansea", "manchester",
               "liverpool", "sheffield", "newcastle", "birmingham", "nottingham", "leicester", "cornwall",
               "yorkshire", "cumbria", "wordpress", "template")
BLOCK_WORDS = ("villa", "villas", "costa", "france", "italy", "greece", "turkey", "thailand", "bali", "usa", "canada",
               "australia", "nz", "car", "cars", "motor", "motors", "vehicle", "jobs", "storage", "boat", "boats",
               "marina", "wales", "leeds", "bristol", "devon", "norfolk", "test", "staging", "demo", "dev", "example")
TLDS = ("co.uk", "org.uk", "uk", "london", "com")
# keyword -> (segment, firm type) for the finder; the checker decides the real segment from the site
SEGMENT = {"blockmanagement": ("core", "block management company"), "blockmanagers": ("core", "block management company"),
           "estatemanagement": ("core", "estate / block management company"),
           "residentialmanagement": ("core", "residential management company"),
           "managingagent": ("core", "managing agent"), "managingagents": ("core", "managing agent"),
           "leasehold": ("core", "leasehold management company")}
DEFAULT_SEGMENT = ("core", "letting / property management company")

CURSOR = "ctlog_cursor"
LAST_REQ = "ctlog_last_req"            # epoch seconds of the last request to crt.sh
BACKOFF = "ctlog_backoff"              # json {"until": epoch, "seconds": n, "why": str}
MAXID = "ctlog_maxid:"                 # highest certificate id read per keyword


def _cfg(ctx) -> dict:
    return ctx.tunables.get("finder", "ctlog", default={}) or {}


def on(ctx) -> bool:
    """finder.ctlog.enabled. FIND1 16 Dec: OFF - crt.sh's robots.txt refuses our user agent, so the feed has never
    read anything (source_error 'robots.txt disallows'); every 6-hour run and supply pull was wasted. 'enabled' wins;
    the older "on" key is still read, and so is a bare YAML on: key (YAML 1.1 reads it as the boolean True), so
    'on: false' written either way switches it off. Nothing set -> off."""
    cfg = _cfg(ctx)
    for key in ("enabled", "on", True):
        if key in cfg:
            return bool(cfg[key])
    return False


def keywords(ctx) -> list[str]:
    kws = [re.sub(r"[^a-z0-9-]", "", str(k).lower()) for k in (_cfg(ctx).get("keywords") or KEYWORDS)]
    return [k for k in kws if len(k) >= 5]


def _blocklist(ctx) -> re.Pattern:
    extra = [re.escape(str(x).lower()) for x in (_cfg(ctx).get("blocklist") or []) if str(x).strip()]
    parts = "|".join(list(BLOCK_PARTS) + extra)
    words = "|".join(BLOCK_WORDS)
    return re.compile(r"(?:" + parts + r")|(?:^|[^a-z])(?:" + words + r")(?:[^a-z]|$)")


def ensure_table(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS ctlog_domains (domain TEXT PRIMARY KEY, keyword TEXT, "
               "first_seen TEXT, cert_id INTEGER, status TEXT NOT NULL DEFAULT 'new', firm_id INTEGER, why TEXT, "
               "seen_at TEXT NOT NULL DEFAULT (datetime('now')), added_at TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS ctlog_domains_status ON ctlog_domains(status, first_seen)")


# ---------------------------------------------------------------- reading crt.sh politely
def _now_s() -> float:
    return time.time()


def backoff_left(ctx) -> int:
    raw = ctx.db.kv_get(BACKOFF)
    if not raw:
        return 0
    try:
        return max(0, int(json.loads(raw).get("until", 0) - _now_s()))
    except (ValueError, TypeError):
        return 0


def _back_off(ctx, why: str) -> None:
    try:
        prev = int(json.loads(ctx.db.kv_get(BACKOFF) or "{}").get("seconds", 0))
    except (ValueError, TypeError):
        prev = 0
    secs = min(BACKOFF_MAX_S, max(BACKOFF_FIRST_S, prev * 2))
    ctx.db.kv_set(BACKOFF, json.dumps({"until": int(_now_s() + secs), "seconds": secs, "why": why[:120]}))
    ctx.db.log_event("source_error", source=SOURCE, data={"why": why[:200], "backoff_s": secs})


def can_request(ctx) -> tuple[bool, str]:
    if backoff_left(ctx):
        return False, f"backing off ({backoff_left(ctx) // 60} min left)"
    last = float(ctx.db.kv_get(LAST_REQ, "0") or 0)
    if _now_s() - last < MIN_GAP_S:
        return False, "last request under 2 minutes ago"
    return True, ""


def _http_get(ctx, url: str) -> tuple[int, str, str | None]:
    """(status, text, error). One request, robots.txt respected, honest user agent (ctx.fetcher.client)."""
    import httpx
    if not ctx.fetcher.allowed(url):
        return 0, "", "robots.txt disallows"
    try:
        with ctx.fetcher.client.stream("GET", url, timeout=httpx.Timeout(TIMEOUT_S)) as r:
            chunks, size = [], 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    return r.status_code, "", "answer over 25 MB"
                chunks.append(chunk)
            return r.status_code, b"".join(chunks).decode(r.encoding or "utf-8", "replace"), None
    except httpx.HTTPError as e:
        return 0, "", type(e).__name__


def fetch(ctx, keyword: str) -> list[dict] | None:
    """crt.sh rows for one keyword, or None (not allowed now, or crt.sh failed - already backed off and logged)."""
    ok, _ = can_request(ctx)
    if not ok:
        return None
    url = CRT.format(q=quote(f"%{keyword}%", safe=""))
    ctx.db.kv_set(LAST_REQ, str(int(_now_s())))
    status, text, err = _http_get(ctx, url)
    if err or status != 200:
        why = err or f"HTTP {status}"
        if status == 404 or err == "robots.txt disallows":
            ctx.db.log_event("source_error", source=SOURCE, data={"why": why, "keyword": keyword})
            return None
        _back_off(ctx, f"{keyword}: {why}")
        return None
    try:
        rows = json.loads(text) if text.strip() else []
    except ValueError:
        _back_off(ctx, f"{keyword}: not JSON (crt.sh busy?)")
        return None
    ctx.db.kv_set(BACKOFF, None)                        # a good answer resets the back-off
    return rows if isinstance(rows, list) else []


# ---------------------------------------------------------------- domains
def registrable(host: str) -> str | None:
    host = host.strip().lower().rstrip(".")
    if not host or "@" in host or " " in host or "*" in host:
        return None
    for pre in ("www.", "mail.", "webmail.", "cpanel.", "autodiscover.", "webdisk.", "cpcalendars.", "cpcontacts."):
        if host.startswith(pre):
            host = host[len(pre):]
    parts = host.split(".")
    if len(parts) < 2:
        return None
    two = ".".join(parts[-2:])
    if two in ("co.uk", "org.uk"):
        return ".".join(parts[-3:]) if len(parts) >= 3 else None
    tld = parts[-1]
    if tld in ("uk", "london", "com"):
        return ".".join(parts[-2:])
    return None


def domains(rows: list[dict]) -> dict[str, dict]:
    """{registrable domain: {first_seen, cert_id}} with the earliest not_before per domain."""
    out: dict[str, dict] = {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        names = set(str(r.get("name_value") or "").split("\n")) | {str(r.get("common_name") or "")}
        nb = str(r.get("not_before") or r.get("entry_timestamp") or "")[:10]
        cid = int(r.get("id") or 0)
        for n in names:
            d = registrable(n)
            if not d:
                continue
            cur = out.get(d)
            if cur is None or (nb and (not cur["first_seen"] or nb < cur["first_seen"])):
                out[d] = {"first_seen": nb or None, "cert_id": max(cid, (cur or {}).get("cert_id", 0))}
            else:
                cur["cert_id"] = max(cur["cert_id"], cid)
    return out


def keep(ctx, store, domain: str, keyword: str, block: re.Pattern | None = None) -> str | None:
    """None when kept, else why not."""
    label = domain.split(".")[0]
    flat = label.replace("-", "")
    if keyword.replace("-", "") not in flat:
        return "keyword not in the name"
    if domain.endswith(".com") and not any(s in flat for s in STRONG):
        return ".com without a strong keyword"
    if (block or _blocklist(ctx)).search(label):
        return "blocklisted word"
    if not store.domain_new(domain):
        return "already known, suppressed or blocked"
    return None


def _name_from(domain: str) -> str:
    label = domain.split(".")[0]
    words = re.sub(r"(lettings|letting|blockmanagement|propertymanagement|estatemanagement|managingagents?|"
                   r"residentialmanagement|propertyservices|estates|residential|leasehold|property|management)",
                   r" \1 ", label.replace("-", " "))
    return " ".join(w.capitalize() for w in words.split())[:120] or domain


def remember(ctx, rows: list[dict], keyword: str) -> dict:
    """crt.sh rows -> new domains in ctlog_domains (status 'new' or 'skipped'). Only certificates newer than the last
    one read for this keyword count."""
    from .store import Store
    ensure_table(ctx.db)
    store, block = Store(ctx), _blocklist(ctx)
    since = int(ctx.db.kv_get(MAXID + keyword, "0") or 0)
    fresh = [r for r in rows if isinstance(r, dict) and int(r.get("id") or 0) > since]
    found = domains(fresh)
    out = {"certs": len(rows), "new_certs": len(fresh), "domains": len(found), "kept": 0, "skipped": 0, "known": 0}
    for d, info in sorted(found.items()):
        if ctx.db.one("SELECT 1 FROM ctlog_domains WHERE domain=?", (d,)):
            out["known"] += 1
            continue
        why = keep(ctx, store, d, keyword, block)
        ctx.db.execute("INSERT OR IGNORE INTO ctlog_domains(domain, keyword, first_seen, cert_id, status, why) "
                       "VALUES (?,?,?,?,?,?)", (d, keyword, info["first_seen"], info["cert_id"],
                                                "new" if why is None else "skipped", why))
        out["kept" if why is None else "skipped"] += 1
    top = max([int(r.get("id") or 0) for r in rows if isinstance(r, dict)] + [since])
    ctx.db.kv_set(MAXID + keyword, str(top))
    return out


def pending(db) -> int:
    """Remembered domains not yet handed to the finder (0 before the table exists)."""
    try:
        return int(db.scalar("SELECT COUNT(*) FROM ctlog_domains WHERE status='new'", default=0) or 0)
    except Exception:                                            # noqa: BLE001 - table not created yet
        return 0


def add_pending(ctx, n: int | None = None) -> dict:
    """Hand up to n remembered domains to the finder (newest certificates first). No network."""
    from .store import Store
    ensure_table(ctx.db)
    n = int(n if n is not None else _cfg(ctx).get("add_per_run", ADD_PER_RUN))
    out = {"added": 0, "skipped": 0}
    if n <= 0:
        return out
    store = Store(ctx)
    fresh_after = (ctx.now().date() - timedelta(days=FRESH_DAYS)).isoformat()
    rows = ctx.db.all("SELECT * FROM ctlog_domains WHERE status='new' ORDER BY first_seen DESC, domain LIMIT ?", (n,))
    for r in rows:
        seg, ftype = next((v for k, v in SEGMENT.items() if k in r["domain"].replace("-", "")), DEFAULT_SEGMENT)
        hints = {"ctlog": True}
        if r["first_seen"] and r["first_seen"] >= fresh_after:
            hints["new_company"] = True          # certificate first seen in the last 30 days: likely a new firm
        fid = store.add(name=_name_from(r["domain"]), website=f"https://{r['domain']}/", source=SOURCE,
                        keyword=r["keyword"], segment=seg, firm_type=ftype, name_placeholder=True, hints=hints)
        if fid:
            out["added"] += 1
            ctx.db.execute("UPDATE ctlog_domains SET status='added', firm_id=?, added_at=datetime('now') WHERE domain=?",
                           (fid, r["domain"]))
        else:
            out["skipped"] += 1
            ctx.db.execute("UPDATE ctlog_domains SET status='skipped', why=COALESCE(why, 'already known or blocked') "
                           "WHERE domain=?", (r["domain"],))
    return out


def run(ctx, *, fetch_now: bool = True, add: int | None = None) -> dict:
    """One keyword (round-robin) from crt.sh, then a batch to the finder."""
    out = {"keyword": None, "fetched": False, "why": None}
    if ctx.paused or not on(ctx):
        return out
    ensure_table(ctx.db)
    t0 = time.monotonic()
    kws = keywords(ctx)
    if fetch_now and kws:
        cur = int(ctx.db.kv_get(CURSOR, "0") or 0) % len(kws)
        kw = kws[cur]
        ok, why = can_request(ctx)
        out["keyword"] = kw
        if ok:
            rows = fetch(ctx, kw)
            if rows is not None:
                out["fetched"] = True
                out.update(remember(ctx, rows, kw))
                ctx.db.kv_set(CURSOR, str((cur + 1) % len(kws)))
            else:
                out["why"] = "crt.sh unavailable (backing off)" if backoff_left(ctx) else "not fetched"
        else:
            out["why"] = why
    out.update(add_pending(ctx, add))
    secs = round(time.monotonic() - t0, 1)
    out["seconds"] = secs
    try:
        from .health import record_run
        record_run(ctx, SOURCE, secs, bool(out["why"] and "backing off" in out["why"]), out["added"])
    except Exception:                                            # noqa: BLE001 - health bookkeeping is optional
        pass
    ctx.db.log_event("ctlog_run", source="finder", data=out)
    return out


# ---------------------------------------------------------------- read-only report
def report(db) -> str:
    lines = ["New-website feed (Certificate Transparency, crt.sh)"]
    try:
        by = {r["status"]: r["n"] for r in db.all("SELECT status, COUNT(*) n FROM ctlog_domains GROUP BY status")}
        lines.append("Domains remembered: " + (" · ".join(f"{k} {v}" for k, v in sorted(by.items())) or "none yet"))
        kw = db.all("SELECT keyword, COUNT(*) n, SUM(status='added') a FROM ctlog_domains GROUP BY keyword "
                    "ORDER BY n DESC LIMIT 14")
        if kw:
            lines.append("By keyword (found/added): " + ", ".join(f"{r['keyword']} {r['n']}/{r['a'] or 0}" for r in kw))
        st = db.all("SELECT f.status, COUNT(*) n FROM ctlog_domains c JOIN firms f ON f.id=c.firm_id "
                    "GROUP BY f.status ORDER BY n DESC")
        if st:
            lines.append("Added firms now: " + " · ".join(f"{r['status']} {r['n']}" for r in st))
        forms = db.scalar("SELECT COUNT(*) FROM ctlog_domains c JOIN firms f ON f.id=c.firm_id WHERE "
                          "f.status IN ('verified','contacted') AND f.channel='form'", default=0)
        lines.append(f"Form-ready from this feed: {forms}")
        why = db.all("SELECT why, COUNT(*) n FROM ctlog_domains WHERE status='skipped' GROUP BY why ORDER BY n DESC "
                     "LIMIT 5")
        if why:
            lines.append("Skipped: " + ", ".join(f"{r['why']} {r['n']}" for r in why))
    except Exception:                                            # noqa: BLE001 - table not created yet
        lines.append("Domains remembered: none yet (job 'ctlog' runs every 6 hours)")
    try:
        runs = db.all("SELECT ts, data FROM events WHERE type='ctlog_run' ORDER BY id DESC LIMIT 6")
        for r in runs:
            d = json.loads(r["data"] or "{}")
            lines.append(f"  {str(r['ts'])[:16]} {d.get('keyword') or '-'}: "
                         + (f"{d.get('new_certs', 0)} new certificates, {d.get('kept', 0)} kept"
                            if d.get("fetched") else f"not fetched ({d.get('why') or '-'})")
                         + f", {d.get('added', 0)} handed to the finder")
        b = db.scalar("SELECT value FROM kv WHERE key=?", (BACKOFF,), default=None)
        if b:
            info = json.loads(b)
            left = int(info.get("until", 0) - time.time())
            if left > 0:
                lines.append(f"Backing off for {left // 60} more min: {info.get('why')}")
    except Exception:                                            # noqa: BLE001
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.ctlog",
                                 description="Read-only: the Certificate Transparency new-website feed.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
