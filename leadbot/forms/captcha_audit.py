"""Re-check CAPTCHA form firms with the per-form CAPTCHA check (agent 5, 15 Dec).

The old check marked a form 'CAPTCHA' when any CAPTCHA script sat anywhere on its page (a newsletter box, a login box,
a cookie banner's service list). This re-judges every firm noted CAPTCHA - or rejected only because its form had one -
from the cached copy of its form page (no web requests unless --fetch), and sorts them:

  * FALSE flags: the CAPTCHA belongs to another form / is only a cookie-banner mention -> the bot can send these itself;
  * real CAPTCHA forms, by kind and by what Ray has to do (just press Send / one tick / type) -> CAPTCHA assist;
  * live-only: the CAPTCHA was seen by the browser (loaded late, a question box) - left as they are.

    python -m leadbot.forms.captcha_audit [--limit 500]     read-only
    python -m leadbot.forms.captcha_audit --fetch 40        also fetch up to 40 form pages with no cached copy (polite)
    python -m leadbot.forms.captcha_audit --apply           write it: false flags -> form leads again (verified firms get
                                                            channel 'form'; firms rejected only for the CAPTCHA go back
                                                            to the checker); real ones get captcha_type / effort in
                                                            their notes. Logs events; never deletes anything.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from . import captcha as CAP

REJECT_LIKE = "no usable form without CAPTCHA, no email (form has a CAPTCHA%"
LIVE_ONLY = ("global:", "script:", "iframe:", "field:")      # signals only the browser saw (late loads, question boxes)
# SUPPLY-RECHECK 17 Dec: the live page's own per-form verdict (inspect.captcha_signals: 'form:' = in / bound to our
# form, 'page:' = on the page and no other form explains it), the live DOM's CAPTCHA nodes / inline calls, and a
# refusal after Send were judged on the LIVE page, which holds everything the cached HTML holds plus what JavaScript
# added. A cached copy that looks clean never overrules them (it would have marked a CAPTCHA form 'false flag').
LIVE_VERDICT = ("form:", "page:", "node:", "inline:", "refused")
LIVE_KINDS = {"human check"}                                  # prefilter / Wix / 'confirm you're human' after Send
TARGET = 250


def form_ok_but_captcha(notes: dict | None) -> bool:
    """A general enquiry form we'd send to if it weren't for its CAPTCHA (agent 14's rule; his copy wins if present)."""
    try:
        from leadbot.assist.core import form_ok_but_captcha as theirs     # agent 14 (CAPTCHA assist)
        return bool(theirs(notes))
    except Exception:
        pass
    if not notes or not notes.get("has_form", True) or not notes.get("captcha") or notes.get("blocked"):
        return False
    if any(notes.get(k) for k in ("no_solicitation", "resident_repair_form", "careers", "unfillable_required",
                                  "multi_step", "platform_widget")):
        return False
    if notes.get("inspected") or "usable" in notes or notes.get("unknown_js"):
        return True
    return notes.get("form_kind", "general") == "general"


def _notes(r) -> dict:
    try:
        return json.loads(r["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


def _variants(url: str) -> list[str]:
    """The same page as the fetcher may have cached it: http/https, with/without www, with/without the end slash."""
    p = urlparse(url)
    host = p.netloc
    hosts = [host, host[4:] if host.startswith("www.") else "www." + host]
    path = p.path or "/"
    paths = [path] + ([path.rstrip("/")] if path.endswith("/") and path != "/" else [path + "/"] if not path.endswith("/") else [])
    q = f"?{p.query}" if p.query else ""
    out = [url]
    for scheme in [p.scheme or "https"] + [x for x in ("https", "http") if x != p.scheme]:
        for h in hosts:
            for pa in paths:
                v = f"{scheme}://{h}{pa}{q}"
                if v not in out:
                    out.append(v)
    return out


def cached_html(ctx, url: str) -> tuple[str | None, str]:
    """The fetcher's cached copy of the page (any age), without a web request."""
    for v in _variants(url):
        try:
            cp = ctx.fetcher._cache_path(v)
            if cp.exists():
                d = json.loads(cp.read_text())
                if d.get("text"):
                    return d["text"], d.get("final_url") or v
        except Exception:
            continue
    return None, url


def recheck_html(html: str, page_url: str, domain: str | None) -> dict:
    """Per-form verdict for the page's first general enquiry form (the checker's choice); no such form in the HTML ->
    the page-wide view (conservative)."""
    from leadbot.checker.site import analyse_form                 # lazy: no import cycle
    soup = BeautifulSoup(html, "lxml")
    pa = CAP.analyse_page(soup, {domain} if domain else set(), page_url)
    title = soup.title.get_text(" ") if soup.title else ""
    best = None
    for f in soup.find_all("form"):
        try:
            if analyse_form(f, page_url, title)["kind"] == "general":
                best = f
                break
        except Exception:
            continue
    res = CAP.decide(pa, best)
    res["form"] = "general form" if best is not None else "whole page (no general form in the HTML)"
    return res


def verdict(notes: dict, res: dict) -> str:
    """captcha | false_flag | live_only. A false flag needs a reason we can see in the HTML (the CAPTCHA belongs to
    another form, a cookie banner, settings that load nothing); anything else the HTML can't explain - a CAPTCHA the
    browser saw load late, a question box drawn by JavaScript - is left as it is."""
    if res["protected"]:
        return "captcha"
    sig = [str(s) for s in (notes.get("captcha_signals") or [])]
    if any(s.startswith(LIVE_ONLY) for s in sig):
        return "live_only"
    kinds = {str(k) for k in (notes.get("captcha_kind") or [])}
    if any(s.startswith(LIVE_VERDICT) for s in sig) or kinds & LIVE_KINDS or notes.get("human_check") \
            or notes.get("captcha_refused") or ("browser" in kinds and not sig):
        return "live_only"                 # the live page saw it (see LIVE_VERDICT): a cached copy never clears it
    if not res.get("elsewhere"):
        return "live_only"
    return "false_flag"


def _usable_without_captcha(notes: dict) -> bool:
    return not any(notes.get(k) for k in ("no_solicitation", "resident_repair_form", "careers", "unfillable_required")) \
        and notes.get("form_kind", "general") in ("general", "unknown", None)


def scan(ctx, limit: int = 500, fetch: int = 0) -> dict:
    db = ctx.db
    rows = db.all(
        "SELECT * FROM firms WHERE form_url IS NOT NULL AND status != 'dnc' AND ("
        " (json_valid(form_notes) AND COALESCE(json_extract(form_notes,'$.captcha'),0)=1)"
        " OR channel IN ('ray','assist') OR (status='rejected' AND reject_reason LIKE ?)) "
        "ORDER BY score IS NULL, score DESC, id LIMIT ?", (REJECT_LIKE, int(limit)))
    out = {"looked": len(rows), "no_copy": 0, "fetched": 0, "items": []}
    for r in rows:
        notes = _notes(r)
        html, final = cached_html(ctx, r["form_url"])
        if html is None and out["fetched"] < fetch:
            try:
                page = ctx.fetcher.get(r["form_url"])
                out["fetched"] += 1
                if page.ok:
                    html, final = page.text, page.final_url or r["form_url"]
            except Exception:
                html = None
        if html is None:
            out["no_copy"] += 1
            continue
        res = recheck_html(html, final, r["domain"])
        v = verdict(notes, res)
        out["items"].append({"id": r["id"], "name": r["name"], "domain": r["domain"], "status": r["status"],
                             "channel": r["channel"], "rejected": r["status"] == "rejected",
                             "corporate": r["is_corporate"] == 1, "verdict": v, "res": res, "notes": notes,
                             "assist_ready": v == "captcha" and r["status"] in ("verified", "contacted")
                             and r["is_corporate"] == 1 and form_ok_but_captcha(notes)})
    return out


def apply(ctx, scan_out: dict) -> Counter:
    db, c = ctx.db, Counter()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    from leadbot.checker.check import usable_form
    for it in scan_out["items"]:
        notes, res, fid = it["notes"], it["res"], it["id"]
        if it["verdict"] == "false_flag":
            n2 = {**notes, "captcha": False, "captcha_kind": [], "captcha_signals": [], "captcha_type": "none",
                  "captcha_rechecked": {"at": now, "was": [str(s)[:80] for s in (notes.get("captcha_signals") or [])][:4]
                                        or list(notes.get("captcha_kind") or [])[:4],
                                        "why": res.get("elsewhere", [])[:3]}}
            for k in ("captcha_effort", "captcha_evidence", "captcha_ambiguous"):
                n2.pop(k, None)
            if n2.get("inspected") or "usable" in n2:
                n2["usable"] = _usable_without_captcha(n2)
            db.execute("UPDATE firms SET form_notes=?, updated_at=datetime('now') WHERE id=?", (json.dumps(n2), fid))
            if it["status"] in ("verified", "contacted") and (it["channel"] or "") in ("", "email", "ray", "none", "assist") \
                    and usable_form(n2):
                db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=?", (fid,))
                c["to_form"] += 1
            elif it["status"] == "rejected":
                db.execute("UPDATE firms SET status='found', reject_reason=NULL, updated_at=datetime('now') "
                           "WHERE id=? AND status='rejected' AND reject_reason LIKE ?", (fid, REJECT_LIKE))
                c["to_checker"] += 1
            c["false_flag"] += 1
        elif it["verdict"] == "captcha":
            n2 = {**notes, **CAP.note_fields(res),
                  "captcha_kind": sorted(set(notes.get("captcha_kind") or []) | set(res["families"]))}
            db.execute("UPDATE firms SET form_notes=?, updated_at=datetime('now') WHERE id=?", (json.dumps(n2), fid))
            c["typed"] += 1
        else:
            continue
        db.log_event("captcha_recheck", fid, "forms", {"verdict": it["verdict"], "kind": res["kind"],
                                                       "effort": res.get("effort"), "why": (res.get("elsewhere") or
                                                                                            res.get("evidence") or [])[:2]})
    db.log_event("captcha_audit_apply", None, "forms", dict(c))
    return c


def assist_supply(ctx, target: int = TARGET, limit: int = 20000) -> dict:
    """CAPTCHA-form firms Ray could clear today (CAPTCHA assist): first-time + 2-week rotation due, gate estimate."""
    from leadbot.checker.gate import RAY_CHANNEL, touches
    db = ctx.db
    rot = int((ctx.limits.get("forms", default={}) or {}).get("rotation_days", 14))
    gap = int((ctx.limits.get("contact_rules", default={}) or {}).get("min_days_between_messages", 30))
    today = ctx.now().date()
    rows = db.all(
        "SELECT f.* FROM firms f WHERE f.status IN ('verified','contacted') AND f.is_corporate=1 AND f.form_url IS NOT NULL "
        " AND json_valid(f.form_notes) AND COALESCE(json_extract(f.form_notes,'$.captcha'),0)=1 "
        " AND NOT EXISTS (SELECT 1 FROM suppression s WHERE s.kind='domain' AND s.value=f.domain) LIMIT ?", (limit,))
    first = due = later = unfit = 0
    kinds: Counter = Counter()
    for r in rows:
        notes = _notes(r)
        if not form_ok_but_captcha(notes):
            unfit += 1
            continue
        try:
            past, replied = touches(ctx, r)
        except Exception:
            continue
        if replied:
            continue
        if not past:
            first += 1
        elif any(ch == "form" for _, ch in past) and (today - past[-1][0]).days >= rot and \
                (past[-1][1] == "form" or (today - past[-1][0]).days >= gap):
            due += 1
        elif all(ch != "form" for _, ch in past) and (today - past[-1][0]).days >= gap and \
                all(ch == RAY_CHANNEL for _, ch in past):
            first += 1                    # only Ray's own old emails: still a first form
        else:
            later += 1
            continue
        kinds[CAP.notes_kind(notes)[1] or "unknown"] += 1
    waiting = int(db.scalar("SELECT COUNT(*) FROM firms WHERE status='rejected' AND reject_reason LIKE ?",
                            (REJECT_LIKE,), 0))
    total = first + due
    return {"first": first, "rotation_due": due, "not_yet": later, "unfit": unfit, "total": total, "target": target,
            "short": max(0, target - total), "by_effort": dict(kinds), "rejected_waiting": waiting}


def supply_line(s: dict) -> str:
    eff = " · ".join(f"{CAP.EFFORT_LABEL.get(k, k)} {v}" for k, v in sorted(
        s["by_effort"].items(), key=lambda kv: CAP.EFFORT_RANK.get(kv[0], 9)))
    head = (f"SUPPLY: CAPTCHA forms Ray could do today: {s['first']} first-time + {s['rotation_due']} rotation due = "
            f"{s['total']} of {s['target']}")
    tail = (f" -> short by {s['short']}: the finder must find more CAPTCHA-form firms" if s["short"]
            else " -> enough for today")
    more = f"\n        plus {s['rejected_waiting']} rejected only for their CAPTCHA, waiting for a re-check" \
        if s["rejected_waiting"] else ""
    return head + tail + (f"\n        by effort: {eff}" if eff else "") + more


def render(out: dict, applied: Counter | None, supply: dict | None, limit: int) -> str:
    items = out["items"]
    by_v = Counter(i["verdict"] for i in items)
    cap = [i for i in items if i["verdict"] == "captcha"]
    lines = [f"CAPTCHA AUDIT · {datetime.now().strftime('%a %d %b %H:%M')} · "
             f"{'APPLIED' if applied is not None else 'read-only'} · {out['looked']} firms looked at (limit {limit})"]
    lines.append(f"  no cached copy: {out['no_copy']}" + (f" (fetched {out['fetched']})" if out["fetched"] else
                                                          " (add --fetch N to fetch politely)" if out["no_copy"] else ""))
    lines.append(f"  real CAPTCHA forms: {len(cap)} (of which {sum(1 for i in cap if i['res']['ambiguous'])} only "
                 f"page-wide, no other form explains it)")
    k = Counter(i["res"]["kind"] for i in cap)
    if k:
        lines.append("     by kind: " + " · ".join(f"{CAP.KIND_LABEL.get(a, a)} {b}" for a, b in k.most_common()))
        e = Counter(i["res"]["effort"] or "unknown" for i in cap)
        lines.append("     what Ray does: " + " · ".join(
            f"{CAP.EFFORT_LABEL.get(a, a)} {b}" for a, b in sorted(e.items(), key=lambda kv: CAP.EFFORT_RANK.get(kv[0], 9))))
    ff = [i for i in items if i["verdict"] == "false_flag"]
    lines.append(f"  FALSE CAPTCHA flags (the bot can send these itself): {len(ff)}"
                 f" ({sum(1 for i in ff if i['rejected'])} were rejected, {sum(1 for i in ff if not i['rejected'])} verified/contacted)")
    for i in ff[:15]:
        why = (i["res"].get("elsewhere") or ["no CAPTCHA on the form or page"])[0]
        lines.append(f"     {i['name'][:34]} ({i['domain']}) [{i['status']}]: {why}")
    lines.append(f"  not explained by the HTML (seen by the browser: late load / question box), left as they are: "
                 f"{by_v.get('live_only', 0)}")
    lines.append(f"  assist-ready now (verified, corporate, form otherwise fine): {sum(1 for i in items if i['assist_ready'])}"
                 f" · rejected CAPTCHA-only firms re-judged: {sum(1 for i in items if i['rejected'])}")
    if applied is not None:
        lines.append(f"  APPLIED: {applied.get('false_flag', 0)} false flags cleared ({applied.get('to_form', 0)} now form "
                     f"leads, {applied.get('to_checker', 0)} back to the checker) · {applied.get('typed', 0)} CAPTCHA "
                     f"forms got their kind / effort")
    if supply:
        lines.append(supply_line(supply))
    return "\n".join(lines)


def main(argv: list[str] | None = None, ctx=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--fetch", type=int, default=0, help="fetch up to N form pages with no cached copy (polite)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    out = scan(ctx, a.limit, a.fetch)
    applied = apply(ctx, out) if a.apply else None
    try:
        supply = assist_supply(ctx)
    except Exception as e:                       # the estimate must never stop the audit
        supply = None
        print(f"(supply estimate failed: {type(e).__name__})", file=sys.stderr)
    print(render(out, applied, supply, a.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
