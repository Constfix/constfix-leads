"""Wrong websites the finder guessed (LEAD3 16 Dec; research R2 round 3, rules R6 / R7).

Live audit (778 guessed sites): about 0.4% are wrong - #1859 FALCON ESTATES (AYLESBURY) LTD -> falcontaxis.co.uk (a taxi
firm at the same registered office), #2941 SOUTH DOWNS REAL ESTATE LIMITED -> nyetimber.com (a wine estate), both
proved only by 'registered postcode + name'; #2955 R S FIRE PROTECTION UK LTD -> rsfireprotectioncouk.kinsta.cloud (a
hosting staging copy; a form was sent there on 15 Dec, rotation due 29 Dec).
The finder now refuses both for new firms (guess.r6_hold, store.staging_host). This sweep re-judges the firms already
in the table, once per RULES_VERSION, with no web request:
  R7  the website is a hosting platform's staging / preview address           -> rejected
  R6  a guessed site whose domain carries a word that neither the company's (or a previous) name nor a property /
      generic / place word explains, and none of its cached pages shows the company number -> rejected
Rejected = no more messages (the send gate needs verified / contacted); nothing is deleted; event 'wrong_site'.
Firms that replied, or that Ray marked, are never touched. Read-only report (allowlisted):
    python -m leadbot.finder.wrong_site --report
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from .guess import r6_words
from .store import staging_host

RULES_VERSION = "1"
KEY = "wrong_site_sweep"
GUESSED = ("ch_bulk", "companies_house", "ico", "rsh", "rmc_self", "agent_relink", "safeagent", "new_companies")
STATUSES = ("found", "checking", "verified", "contacted")
R7_REASON = "website is a hosting / staging address, not the firm's own site (R7)"
R6_REASON = "website looks like another business at the same address ('{w}' in the domain, no company number) (R6)"
PAGES = ("", "contact-us", "contact", "about-us", "about")


def _cached_texts(cache_dir: Path | None, website: str | None, form_url: str | None) -> list[str]:
    """Raw HTML of the firm's pages in the crawl cache (never a request)."""
    if not cache_dir or not website:
        return []
    base = website.rstrip("/") + "/"
    urls = [base + p for p in PAGES] + [website, website.rstrip("/")] + ([form_url] if form_url else [])
    out = []
    for u in dict.fromkeys(urls):
        cp = Path(cache_dir) / (hashlib.sha256(u.encode()).hexdigest() + ".json")
        try:
            if cp.exists():
                out.append(json.loads(cp.read_text()).get("text") or "")
        except Exception:                # noqa: BLE001
            continue
    return out


def _number_shown(texts: list[str], no: str | None) -> bool:
    if not no:
        return False
    digits = no.strip().upper().lstrip("0") if no.strip().isdigit() else no.strip().upper()
    rx = re.compile(r"(?i)\b0*" + re.escape(digits) + r"\b")
    return any(rx.search(t or "") for t in texts)


def judge(db, firm, cache_dir: Path | None) -> tuple[str, str, list[str]] | None:
    """-> (rule, reason, words) when the firm's website is wrong, else None."""
    dom = firm["domain"] or ""
    if staging_host(dom):
        return "R7", R7_REASON, []
    if (firm["source"] or "") not in GUESSED or not firm["company_no"]:
        return None
    words = r6_words(dom, firm["name"])                  # current name only (R2: a previous brand can be another business)
    if not words:
        return None
    if _number_shown(_cached_texts(cache_dir, firm["website"], firm["form_url"]), firm["company_no"]):
        return None                      # the site shows the company number: it is theirs after all
    return "R6", R6_REASON.format(w=words[0]), words


def _rows(db):
    marks = ",".join("?" * len(STATUSES))
    return db.all(f"SELECT * FROM firms WHERE status IN ({marks}) AND NOT EXISTS (SELECT 1 FROM replies r WHERE "
                  f"r.firm_id=firms.id AND r.category NOT IN ('bounce','ooo','autoack','newsletter')) ORDER BY id",
                  STATUSES)


def plan(db, cache_dir: Path | None) -> list[tuple]:
    out = []
    for f in _rows(db):
        if not (staging_host(f["domain"] or "") or (f["source"] or "") in GUESSED):
            continue
        j = judge(db, f, cache_dir)
        if j:
            out.append((f, *j))
    return out


def sweep(ctx, apply: bool = True) -> dict | None:
    """Once per RULES_VERSION: reject the firms whose guessed website is wrong (R6) or a staging address (R7)."""
    if ctx.db.kv_get(KEY) == RULES_VERSION:
        return None
    cache = getattr(ctx.settings, "cache_dir", None)
    found = plan(ctx.db, Path(cache) if cache else None)
    res = {"rejected": 0, "R6": 0, "R7": 0, "ids": []}
    for f, rule, reason, words in found:
        res[rule] += 1
        res["ids"].append(f["id"])
        if not apply:
            continue
        ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') WHERE id=?",
                       (reason, f["id"]))
        ctx.db.log_event("wrong_site", f["id"], "finder", {"rule": rule, "domain": f["domain"], "words": words,
                                                          "was": f["status"], "channel": f["channel"]})
        res["rejected"] += 1
    if apply:
        ctx.db.kv_set(KEY, RULES_VERSION)
        ctx.db.log_event("wrong_site_sweep", source="finder", data={k: v for k, v in res.items() if k != "ids"})
    return res


def report_lines(db, cache_dir: Path | None) -> list[str]:
    found = plan(db, cache_dir)
    done = db.kv_get(KEY) == RULES_VERSION if hasattr(db, "kv_get") else False
    out = [f"Wrong-site rules (R6 postcode-only proof + a foreign word in the domain; R7 staging / platform host): "
           f"{len(found)} firm(s) {'were' if done else 'would be'} rejected"
           + (" (sweep already applied)" if done else " by the one-off sweep") + "."]
    for f, rule, reason, words in found:
        out.append(f"  #{f['id']} {rule} {f['name'][:44]:44} {f['domain'] or '':36} {f['status']}/{f['channel'] or '-'}"
                   + (f"  words: {', '.join(words)}" if words else ""))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.wrong_site",
                                 description="Read-only: firms whose guessed website the R6 / R7 rules reject.")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    for line in report_lines(RODB(st.db_path), st.cache_dir):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
