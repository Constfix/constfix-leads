"""One-time re-judge of verified firms nobody has contacted yet, with the CURRENT fit rules (BUG1, coordinator 16 Dec).

New rules only judge new checks: BUG1's 'not a property business' rules and the 'works abroad' check
(checker/oddities.py), ENH1's finance-only rule (checker/landlords.py), ENH1's umbrella-body rule (checker/umbrella.py) and the second look at the 'mortgage broker /
conveyancer' and 'property sourcing' drops (firm_types.judged). Firms verified before them - and not yet contacted -
would still get forms. This applies the same rules, the same way the checker does, to those firms once:

  - which firms: status 'verified', never engaged (no message beyond blocked / failed / dry run / skipped, no reply,
    nothing in Ray's queues, not in the contact history, not one of Ray's own past form firms - activity._NOT_ENGAGED)
  - what drops a firm: only a CLEAR reject by these rules on its own pages: a firm-type drop rule (after ENH1's second
    look; a Fixflo user keeps its pass, as in the checker), finance-only, a 'not a property business' rule, works
    abroad; (v3) a firm whose own postcodes are only in districts outside our counties (rules.OUT_DISTRICTS). Nothing
    else is re-judged here (the rest of area, PECR, still-alive and the rest stay as they were decided).
  - pages: the crawl cache first; a site that isn't cached is fetched politely, as the checker would. No AI, ever.
  - each drop: status 'rejected' + the rule's reason, a 'rejected' event (source 'rejudge') with what the firm was
    (segment, firm type, score, channel), kv rejudge:<version>:<id> = 'dropped'. Nothing is deleted.
  - reversible: python -m leadbot.checker.rejudge --undo [--rule KEY] --apply puts the firms it dropped (and that
    are still rejected for that reason) back to 'verified'.
  - switch + pace: limits checker.rejudge {on: false, per_hour: 200} (also in the app's Settings). OFF until the
    dry-run report has been read:
        python -m leadbot.checker.rejudge --report [--limit N] [--examples 20]   (read-only, crawl cache, no AI)
  - once per VERSION: every firm is judged once (kv), then the job stops. Bump VERSION to run it again.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

VERSION = "4"     # TRADES1 17 Dec: + trade-contractor names (oddities 'trade': Primelectrics, electricians, builders,
#                   maintenance / installation firms ...); v3 ENH-A 17 Dec: + security / guarding firms (oddities) and postcode districts outside our counties
#                   (rules.OUT_DISTRICTS: Hampshire / Oxfordshire / Suffolk inside GU / RG / CO); v2: ENH2 newspaper /
#                   bank / software rules; v1 never ran live
KV = f"rejudge:{VERSION}:"
DONE = f"rejudge_done:{VERSION}"
SOURCE = "rejudge"
PER_HOUR_MAX = 500


def settings(ctx) -> dict:
    """{'on': bool, 'per_hour': int} from limits checker.rejudge (off and 200 when not set)."""
    try:
        cfg = ctx.limits.get("checker", "rejudge", default={}) or {}
    except Exception:                 # noqa: BLE001 - no limits object (tests, reports)
        cfg = {}
    try:
        per = int(cfg.get("per_hour", 200))
    except (TypeError, ValueError):
        per = 200
    return {"on": cfg.get("on", False) is True, "per_hour": max(1, min(PER_HOUR_MAX, per))}


def candidates(db, limit: int | None = None, skip_done: bool = True) -> list:
    """Verified firms nobody engaged with, oldest first, not judged yet in this version."""
    from .activity import _NOT_ENGAGED
    rows = db.all(f"SELECT f.* FROM firms f WHERE f.status='verified' AND {_NOT_ENGAGED} ORDER BY f.id")
    if skip_done:
        done = {r["key"] for r in db.all("SELECT key FROM kv WHERE key LIKE ?", (KV + "%",))}
        rows = [r for r in rows if f"{KV}{r['id']}" not in done]
    return rows[:limit] if limit else rows


def _on_fixflo(db, firm) -> bool:
    try:
        from leadbot.portal_hosts import tags_of
        return "fixflo" in tags_of(db, firm["id"])
    except Exception:                 # noqa: BLE001 - read-only DBs in reports may lack the table
        return False


def verdict(ctx, firm, site) -> tuple[str | None, str | None]:
    """(rule key, reject reason) when the current rules clearly reject this firm on its own pages, else (None, None).
    The same decisions, in the same order, as checker/check.py makes them."""
    from ..db import norm_domain
    from . import finance_legal, firm_types, landlords, oddities
    db = ctx.db
    name, strong, text = firm["name"], site.strong or "", site.scan or ""
    domain = firm["domain"] or norm_domain(firm["website"])
    on_fixflo = _on_fixflo(db, firm)
    try:
        sic = landlords.sic_of(db, firm) if landlords.enabled() else None
    except Exception:                 # noqa: BLE001
        sic = None
    ftv, skip, _kept = firm_types.judged(ctx, name, strong, text, set(site.domains or ()) | {domain}, sic)
    if ftv.drop and not (on_fixflo and ftv.key not in ("public_body", "public_attraction")):
        return f"firm_type:{ftv.key}", ftv.reason
    if landlords.enabled() and not on_fixflo and finance_legal.KEY not in skip and \
            landlords.finance_only(name, strong, text, sic):
        return "finance_only", landlords.FINANCE_REASON
    from . import umbrella               # ENH1: membership / umbrella bodies, directories, redress schemes
    if umbrella.enabled() and not on_fixflo and umbrella.judge(name, strong, text,
                                                               set(site.domains or ()) | {domain})[0]:
        return "umbrella", umbrella.UMBRELLA
    act, why, _seg, _ft = oddities.judge(name, strong, firm["segment"], firm["firm_type"])
    if act == "reject":
        return "not_property", why
    pcs = list(site.postcodes or []) + [p for p in (getattr(site, "pc_more", None) or {}) if p]
    pcs += [firm["postcode"]] if firm["postcode"] else []
    far = oddities.abroad(strong, text, list(dict.fromkeys(pcs)))
    if far:
        return "abroad", far
    out = out_of_county(pcs)
    if out:
        return "out_district", out
    return None, None


def out_of_county(pcs) -> str | None:
    """ENH-A 17 Dec: the firm's own postcodes include a district outside our counties (rules.OUT_DISTRICTS, e.g. GU34
    Alton) and none is in our area -> the reason, else None. Only this clear case: area is otherwise not re-judged."""
    from . import rules
    own = [p for p in dict.fromkeys(str(x).strip() for x in pcs or () if x) if p.upper() not in rules.IGNORE_POSTCODES]
    outs = [rules.out_district(p) for p in own]
    if not any(outs) or any(rules.postcode_closeness(p) > 0 for p in own):
        return None
    d = next(o for o in outs if o)
    return f"{rules.OUT_DISTRICTS_WORDS.get(d, 'outside our counties')} ({d}): outside our area"


def _drop(ctx, firm, rule: str, reason: str) -> bool:
    from .activity import _NOT_ENGAGED
    db = ctx.db
    cur = db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') WHERE id=? AND "
                     f"status='verified' AND id IN (SELECT f.id FROM firms f WHERE f.id=? AND {_NOT_ENGAGED})",
                     (reason[:300], firm["id"], firm["id"]))
    if not cur.rowcount:
        return False
    db.log_event("rejected", firm["id"], SOURCE, {"reason": reason, "rule": rule, "version": VERSION,
                                                  "was": {k: firm[k] for k in ("status", "segment", "firm_type",
                                                                               "score", "channel")}})
    return True


def run(ctx, limit: int | None = None, apply: bool = True) -> dict | None:
    """One batch (the job: once an hour, `per_hour` firms). None when switched off or finished."""
    st = settings(ctx)
    if apply and (not st["on"] or ctx.db.kv_get(DONE)):
        return None
    from .site import crawl
    rows = candidates(ctx.db, limit or st["per_hour"])
    out = {"looked": 0, "dropped": 0, "kept": 0, "no_site": 0, "rules": Counter(), "sample": []}
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            rule, reason = verdict(ctx, f, site) if site.pages else ("no_site", None)
        except Exception:             # noqa: BLE001 - one odd site never stops the batch; judged again next version
            rule, reason = "error", None
        if rule in ("no_site", "error"):
            out["no_site"] += 1
            mark = rule
        elif rule:
            mark = "kept"
            if not apply or _drop(ctx, f, rule, reason):
                out["dropped"] += 1
                out["rules"][rule] += 1
                mark = "dropped"
                if len(out["sample"]) < 10:
                    out["sample"].append(f"{f['name']} ({f['domain']}): {reason}")
        else:
            out["kept"] += 1
            mark = "kept"
        if apply:
            ctx.db.kv_set(f"{KV}{f['id']}", mark)
    out["rules"] = dict(out["rules"])
    if apply:
        if len(rows) < (limit or st["per_hour"]):
            ctx.db.kv_set(DONE, ctx.db.scalar("SELECT datetime('now')"))
        if out["looked"]:
            ctx.db.log_event("rejudge", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


def undo(ctx, rule: str | None = None, apply: bool = False) -> dict:
    """Put the firms this version dropped back to 'verified' (only those still rejected for the same reason)."""
    db = ctx.db
    out = {"found": 0, "restored": 0}
    for ev in db.all("SELECT firm_id, data FROM events WHERE type='rejected' AND source=? ORDER BY id", (SOURCE,)):
        try:
            d = json.loads(ev["data"] or "{}")
        except ValueError:
            continue
        if d.get("version") != VERSION or (rule and d.get("rule") != rule):
            continue
        out["found"] += 1
        if not apply:
            continue
        cur = db.execute("UPDATE firms SET status='verified', reject_reason=NULL, updated_at=datetime('now') "
                         "WHERE id=? AND status='rejected' AND reject_reason=?", (ev["firm_id"], d.get("reason")[:300]))
        if cur.rowcount:
            out["restored"] += 1
            db.kv_set(f"{KV}{ev['firm_id']}", "restored")
            db.log_event("rejudge_undo", ev["firm_id"], "checker", {"rule": d.get("rule"), "reason": d.get("reason")})
    return out


# ---------------------------------------------------------------- read-only report (diagnostics)
def report(a) -> str:
    """Dry run on the crawl cache only: how many verified, never-contacted firms the current rules would drop, by
    rule and reason, with examples. No network, no AI, database read-only."""
    from types import SimpleNamespace

    from ..tools.reject_sample import _setup, build_site, mask
    a.ch, a.ch_max = False, 0
    db, fetcher, _ctx, _places, _segs = _setup(a)
    rows = candidates(db, a.limit, skip_done=False)
    ctx = SimpleNamespace(db=db, tunables=_DictTunables(_live_tunables(db)))
    rules, reasons, examples, nocache = Counter(), Counter(), [], 0
    for f in rows:
        try:
            site = build_site(fetcher, f)
        except Exception:             # noqa: BLE001
            site = None
        if site is None or not site.pages:
            nocache += 1
            continue
        try:
            rule, reason = verdict(ctx, f, site)
        except Exception as e:        # noqa: BLE001 - shown, never stops the report
            rule, reason = "error", type(e).__name__
        if not rule:
            continue
        rules[rule.split(":")[0]] += 1
        reasons[reason] += 1
        if len(examples) < a.examples:
            examples.append(f"  {rule:22} {mask(f['name'], 45)}  {f['domain']}  [{f['firm_type']}]: {reason}")
    n = sum(rules.values())
    out = [f"Re-judge dry run (version {VERSION}): {len(rows)} verified firms nobody has contacted; {nocache} have no "
           f"pages in the crawl cache (the job fetches those politely); the current rules would drop {n}.", "",
           "By rule: " + (", ".join(f"{k} {v}" for k, v in rules.most_common()) or "none"), "By reason:"]
    out += [f"  {v:4}  {k}" for k, v in reasons.most_common(15)]
    out += ["", f"Examples ({len(examples)}):"] + examples
    return "\n".join(out)


def _live_tunables(db) -> dict:
    """The tunables the bot runs with (tunables table, else config/tunable.yaml), read-only - as the other reports."""
    try:
        from pathlib import Path

        from ..config import load_settings
        from ..tools.reject_sample import ro_tunables
        st = load_settings()
        path = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
        return ro_tunables(db, path)
    except Exception:                 # noqa: BLE001 - the firm-type rules then use their built-in defaults
        return {}


class _DictTunables:
    def __init__(self, data: dict):
        self.data = data or {}

    def get(self, *keys, default=None):
        cur = self.data
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.rejudge",
                                 description="Re-judge verified, never-contacted firms with the current fit rules.")
    ap.add_argument("--report", action="store_true", help="read-only dry run on the crawl cache (no AI)")
    ap.add_argument("--undo", action="store_true", help="put the firms this version dropped back (dry run without --apply)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rule")
    ap.add_argument("--limit", type=int, default=5000)
    ap.add_argument("--examples", type=int, default=20)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if a.report:
        print(report(a))
        return 0
    if a.undo:
        from ..context import build_context
        print(json.dumps(undo(build_context(), a.rule, a.apply)))
        return 0
    ap.error("give --report (read-only) or --undo [--apply]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
