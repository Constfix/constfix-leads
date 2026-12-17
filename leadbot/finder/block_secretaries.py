"""Managing agents named as the COMPANY SECRETARY (or a corporate director) of residents' block companies at shared
offices (SOURCES, 17 Dec; Ray's goal 1,000 accepted forms a day, supply dry). OFF until Ray says yes:
config/limits.yaml finder.block_secretaries.enabled.

Why: finder/rmc_self.py has 48,143 residents' block companies (RMC / RTM) in our area. 17,710 of them are registered
at 1,552 SHARED offices (3+ block companies at one postcode) where no agent is named - no 'c/o' line, no known agent
at that postcode (live 17 Dec, diag a-src-3). The office is usually the managing agent's (or an accountant's).
A managing agent very often acts as the block company's company SECRETARY, and Companies House lists a corporate
secretary by its company name and company number. So one officers call on one or two block companies per shared
office names the agent there - a block manager, Ray's core target - with its own company number for the website proof.

HOW (Companies House API with our key, free; inside the finder's daily Companies House allowance, counted where
discovery counts it, at most calls_per_day of it):
1. Probe: shared offices biggest first (most block companies): the newest block company there, then (only if
   it names no agent) the oldest.
   From the officers answer ONLY current corporate officers are read (officer_role corporate-secretary /
   corporate-director; never nominee roles - formation agents); every natural person's item is dropped unread:
   no person's name, address, birth date or nationality is ever stored or printed.
2. A corporate officer counts as a candidate agent unless its name is an accountant / solicitor / secretarial /
   formation / registered-office service (new_blocks.NOT_AGENT), another residents' block company or freeholder
   (new_blocks.is_block_company), or a public body. Kept: company name, company number, its registered postcode
   (a company's public address), and how many block companies / offices list it.
3. Lookup: candidates not already known (same company number or name in firms, or the agent path's ch_agents row
   with a firm) -> the free website finder (guess.guess_website: its own site, proved by the company number or
   name + registered postcode) -> Store.add(source 'block_secretary', segment core, hints blocks) -> the normal
   checker (segment from its own site, area, PECR corporate, still alive, do-not-contact, CAPTCHA never solved).
   Nothing is sent from here.

Read-only dry run (diagnostics allowlist):
    python -m leadbot.finder.block_secretaries --report [--offices N]
        probes N shared offices (default 60, a fixed spread sample; <= 2 calls each) and looks up the websites of up
        to 20 new candidate agents: counts, the extrapolation to all shared offices, expected new firms and
        form-capable firms, 20 example DOMAINS; nothing stored, the allowance counter untouched. Then what the
        source holds.
"""
from __future__ import annotations

import argparse
import collections.abc
import re
import sys
import time

from . import keywords, new_blocks
from .store import Store, name_tokens

SOURCE = "block_secretary"
FIRM_TYPE = "managing agent (company secretary of block companies)"
CORP_ROLES = ("corporate-secretary", "corporate-director")
PUBLIC = re.compile(r"(?i)\b(?:council|borough|county|city of|nhs|housing association|homes england|"
                    r"greater london authority)\b")
DEFAULTS = {"enabled": False, "calls_per_day": 400, "calls_per_run": 40, "lookups_per_run": 20,
            "per_office": 2, "offices": ["shared"]}
FORM_RATE = 0.137        # checker average (17 Dec diagnosis): checked firms that come out form-ready, no CAPTCHA

SCHEMA = """
CREATE TABLE IF NOT EXISTS block_secretary_offices (
  postcode TEXT PRIMARY KEY,       -- a shared registered-office postcode of block companies (rmc_self.postcode)
  office TEXT,                     -- rmc_self office class (shared / other)
  calls INTEGER NOT NULL DEFAULT 0,
  found TEXT,                      -- key of the candidate agent found there, or NULL
  result TEXT,
  probed_at TEXT
);
CREATE TABLE IF NOT EXISTS block_secretaries (
  key TEXT PRIMARY KEY,            -- company number, else name tokens
  name TEXT NOT NULL,              -- the corporate officer's company name (never a person)
  company_no TEXT,
  postcode TEXT,                   -- that company's own registered postcode, as Companies House lists it
  blocks INTEGER NOT NULL DEFAULT 0,
  offices INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  result TEXT,
  site TEXT,
  firm_id INTEGER,
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  done_at TEXT
);
CREATE INDEX IF NOT EXISTS block_secretaries_state ON block_secretaries(state, blocks);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    """config/limits.yaml finder.block_secretaries over DEFAULTS (a bare true / false is the switch)."""
    try:
        v = ctx.limits.get("finder", "block_secretaries", default=None)
    except Exception:                                    # noqa: BLE001
        v = None
    out = dict(DEFAULTS)
    if isinstance(v, collections.abc.Mapping):
        out.update({k: (list(x) if isinstance(x, (list, tuple)) else x) for k, x in v.items()})
    elif v is not None:
        out["enabled"] = v
    return out


def enabled(ctx) -> bool:
    from .register_files import is_on
    return is_on(cfg(ctx).get("enabled"))


# ---------------------------------------------------------------- officers -> candidates (no network)
def corporate_officers(answer: dict | None) -> list[dict]:
    """Current corporate secretaries / directors from a Companies House officers answer: {name, company_no,
    postcode} only. Natural persons' items are skipped without reading any of their fields."""
    out = []
    for it in (answer or {}).get("items") or []:
        role = str(it.get("officer_role") or "")
        if role not in CORP_ROLES or it.get("resigned_on"):
            continue
        ident = it.get("identification") or {}
        if str(ident.get("identification_type") or "uk-limited-company") not in (
                "uk-limited-company", "registered-in-uk", "other-corporate-body-or-firm"):
            continue                                     # foreign corporate officers: not a London agent's own record
        name = " ".join(str(it.get("name") or "").split())
        if not name:
            continue
        no = re.sub(r"\s", "", str(ident.get("registration_number") or "")).upper()
        if no.isdigit():
            no = no.zfill(8)
        pc = " ".join(str((it.get("address") or {}).get("postal_code") or "").upper().split())
        out.append({"name": name, "company_no": no if re.fullmatch(r"[A-Z0-9]{8}", no) else None,
                    "postcode": pc or None, "role": role})
    return out


def why_not_agent(name: str) -> str | None:
    """None if this corporate officer can be the block's managing agent, else why not."""
    if new_blocks.PERSON_TITLE.search(name):
        return "a person's title"
    if new_blocks.NOT_AGENT.search(name):
        return "accountant / solicitor / secretarial / formation / registered-office service"
    if new_blocks.is_block_company(name):
        return "another residents' block company / freeholder"
    if PUBLIC.search(name):
        return "public body / housing association (other sources)"
    if not name_tokens(name):
        return "no name"
    return None


def key_of(c: dict) -> str:
    return c.get("company_no") or " ".join(name_tokens(c["name"]))


# ---------------------------------------------------------------- the Companies House allowance
def take_unit(ctx, c: dict) -> bool:
    """One Companies House call inside the finder's daily allowance (finder.ch_requests_per_day, counted with
    discovery's own calls) and at most calls_per_day for this source. False = no call (fail closed)."""
    db = ctx.db
    day = ctx.now().date()
    try:
        daily = int((ctx.tunables.get("finder", default={}) or {}).get("ch_requests_per_day", 2500) or 2500)
    except (TypeError, ValueError, AttributeError):
        daily = 2500
    total_key, mine_key = f"finder_used:ch_requests:{day}", f"finder_used:ch_requests:{SOURCE}:{day}"
    try:
        total, mine = int(db.kv_get(total_key, "0") or 0), int(db.kv_get(mine_key, "0") or 0)
    except (TypeError, ValueError):
        return False
    if mine >= int(c.get("calls_per_day") or 0) or total >= daily:
        return False
    try:
        db.kv_set(mine_key, str(mine + 1))
        db.kv_set(total_key, str(total + 1))
    except Exception:                                    # noqa: BLE001 - read-only database: no count, no call
        return False
    return True


def ch_officers(ctx, company_no: str) -> dict | None:
    from ..checker.apis import _ch_get
    return _ch_get(ctx, f"/company/{company_no}/officers", {"items_per_page": 50})


GET = ch_officers                                       # tests swap this for a fake


def _look(ctx, name: str, company_no: str | None, postcode: str | None) -> str | None:
    from .guess import guess_website
    return guess_website(ctx, name, company_no, postcode)


LOOK = _look                                            # tests swap this for a fake


# ---------------------------------------------------------------- probe / lookup (job)
def offices_queue(ctx, c: dict, n: int, probed: set | None = None, spread: bool = False) -> list[dict]:
    """Shared offices not probed yet, most block companies first: [{postcode, office, blocks, company_nos}].
    spread: n offices spread evenly from the biggest to the smallest (the dry run's sample)."""
    kinds = [k for k in (c.get("offices") or ["shared"]) if k in ("shared", "other")] or ["shared"]
    q = ",".join("?" * len(kinds))
    rows = ctx.db.all(f"SELECT postcode, office, COUNT(*) AS blocks FROM rmc_self WHERE office IN ({q}) AND "
                      "postcode IS NOT NULL AND postcode != '' GROUP BY postcode, office "
                      "ORDER BY CASE office WHEN 'shared' THEN 0 ELSE 1 END, blocks DESC, postcode", tuple(kinds))
    done = probed if probed is not None else {
        r["postcode"] for r in ctx.db.all("SELECT postcode FROM block_secretary_offices")}
    rows = [r for r in rows if r["postcode"] not in done]
    rows = rows[::max(1, len(rows) // max(1, n))][:n] if spread else rows[:n]
    out = []
    per = max(1, min(3, int(c.get("per_office") or 2)))
    for r in rows:
        # the newest block company first (its agent today), then the oldest (an agent appointed long ago is more
        # often its company secretary; a new RTM company often has only resident directors yet)
        newest = [x["company_no"] for x in ctx.db.all(
            "SELECT company_no FROM rmc_self WHERE postcode=? AND office=? ORDER BY COALESCE(incorporated,'') DESC, "
            "company_no LIMIT ?", (r["postcode"], r["office"], per))]
        oldest = [x["company_no"] for x in ctx.db.all(
            "SELECT company_no FROM rmc_self WHERE postcode=? AND office=? ORDER BY COALESCE(incorporated,'9999'), "
            "company_no LIMIT ?", (r["postcode"], r["office"], per))]
        nos = []
        for no in [x for pair in zip(newest, oldest) for x in pair] + newest + oldest:
            if no not in nos:
                nos.append(no)
        out.append({"postcode": r["postcode"], "office": r["office"], "blocks": r["blocks"], "company_nos": nos[:per]})
    return out


def probe_office(ctx, office: dict, take=None, get=None) -> tuple[list[dict], int, str]:
    """-> (candidate agents found at this office, calls made, result). take(): may a call be made now."""
    get = get or GET
    calls, cands, dropped = 0, {}, []
    for no in office["company_nos"]:
        if take is not None and not take():
            return list(cands.values()), calls, "Companies House allowance used up"
        calls += 1
        try:
            ans = get(ctx, no)
        except Exception as e:                           # noqa: BLE001 - busy / down: try this office again later
            return list(cands.values()), calls, f"Companies House error ({type(e).__name__})"
        for o in corporate_officers(ans):
            why = why_not_agent(o["name"])
            if why:
                dropped.append(why)
                continue
            cands.setdefault(key_of(o), o)
        if cands:
            break                                        # the office's agent is named: no second call
    if cands:
        return list(cands.values()), calls, "corporate officer named"
    return [], calls, ("only " + dropped[0]) if dropped else "no corporate secretary / director"


def known(ctx, store: Store, cand: dict) -> str | None:
    """Why this candidate is already ours (None = new)."""
    if cand.get("company_no") and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (cand["company_no"],)):
        return "already a firm (same company number)"
    if store.known_name(cand["name"]):
        return "already a firm (same name)"
    try:
        if ctx.db.one("SELECT 1 FROM ch_agents WHERE key=? AND firm_id IS NOT NULL",
                      (" ".join(name_tokens(cand["name"])),)):
            return "the agent path already has it"
    except Exception:                                    # noqa: BLE001 - no ch_agents table
        pass
    if store.name_blocked(cand["name"]):
        return "name on the do-not-contact / client / chain list"
    return None


def probe(ctx, c: dict, max_calls: int) -> dict:
    ensure_table(ctx)
    stats = {"offices": 0, "calls": 0, "named": 0}
    for office in offices_queue(ctx, c, max(1, max_calls)):
        if stats["calls"] >= max_calls:
            break
        cands, calls, result = probe_office(ctx, office, take=lambda: take_unit(ctx, c))
        stats["calls"] += calls
        if calls == 0:
            break                                        # allowance used up: nothing recorded, next run
        if result.startswith("Companies House"):
            break                                        # busy / used up: this office again next run
        stats["offices"] += 1
        found = None
        for cand in cands:
            k = key_of(cand)
            found = found or k
            ctx.db.execute(
                "INSERT INTO block_secretaries(key, name, company_no, postcode, blocks, offices) VALUES (?,?,?,?,?,1) "
                "ON CONFLICT(key) DO UPDATE SET blocks=blocks+excluded.blocks, offices=offices+1",
                (k, cand["name"], cand["company_no"], cand["postcode"], office["blocks"]))
        stats["named"] += 1 if cands else 0
        ctx.db.execute("INSERT OR REPLACE INTO block_secretary_offices(postcode, office, calls, found, result, "
                       "probed_at) VALUES (?,?,?,?,?,?)",
                       (office["postcode"], office["office"], calls, found, result, ctx.now().isoformat()))
    return stats


def lookup(ctx, store: Store, n: int) -> tuple[list[int], dict]:
    ensure_table(ctx)
    ids: list[int] = []
    stats = {"looked_at": 0, "added": 0}
    for r in ctx.db.all("SELECT * FROM block_secretaries WHERE state='new' ORDER BY blocks DESC, key LIMIT ?", (n,)):
        if store.halt:
            break
        stats["looked_at"] += 1
        why = known(ctx, store, dict(r))
        site, fid = None, None
        if not why:
            site = LOOK(ctx, r["name"], r["company_no"], r["postcode"])
            if not site:
                why = "no website found (no site names the firm)"
            else:
                kw = f"{SOURCE}:{(r['postcode'] or '-').split(' ')[0]}"
                kw_id = keywords.ensure(ctx, kw, SOURCE, "core", None)
                fid = store.add(name=r["name"], website=site, source=SOURCE, keyword=kw, segment="core",
                                firm_type=FIRM_TYPE, company_no=r["company_no"], hints={"blocks": r["blocks"]},
                                evidence={"proof": "website finder (company number / registered postcode)",
                                          "how": f"company secretary / director of {r['blocks']} block companies"})
                why = "added as a firm (checker next)" if fid else "website already known / blocked / duplicate"
                if fid:
                    ids.append(fid)
                    stats["added"] += 1
                    ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
        ctx.db.execute("UPDATE block_secretaries SET state='done', result=?, site=?, firm_id=?, done_at=? WHERE key=?",
                       (why, site, fid, ctx.now().isoformat(), r["key"]))
    return ids, stats


def pending(ctx) -> bool:
    if not enabled(ctx):
        return False
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM block_secretaries WHERE state='new'", default=0)) or \
            bool(offices_queue(ctx, cfg(ctx), 1))
    except Exception:                                    # noqa: BLE001 - no table yet
        return False


def run(ctx, max_new: int = 40) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if getattr(ctx, "paused", False) or not out["enabled"]:
        return out
    c = cfg(ctx)
    if not getattr(ctx.settings, "companies_house_key", None):
        out["error"] = "no Companies House key"
        return out
    try:
        out["probe"] = probe(ctx, c, int(c.get("calls_per_run") or 40))
    except Exception as e:                               # noqa: BLE001
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["adds"] = lookup(ctx, Store(ctx), min(int(max_new), int(c.get("lookups_per_run") or 20)))
    ctx.db.log_event(f"{SOURCE}_run", source=SOURCE, data=out)
    return out


# ---------------------------------------------------------------- read-only dry run
def measure(ctx, out=print, offices: int = 60, sample: int = 20, get=None, look=None) -> dict:
    """Probe a fixed spread of `offices` shared offices (<= per_office calls each, nothing stored, the allowance
    counter untouched), look up the websites of up to `sample` new candidates, and extrapolate."""
    c = cfg(ctx)
    get, look = get or GET, look or LOOK
    store = Store(ctx)
    out(f"Block companies' corporate secretaries -> managing agents (source '{SOURCE}'). Switch: config/limits.yaml "
        f"finder.block_secretaries.enabled = {c.get('enabled')}")
    try:
        total = ctx.db.scalar("SELECT COUNT(DISTINCT postcode) FROM rmc_self WHERE office='shared'", default=0) or 0
        blocks = ctx.db.scalar("SELECT COUNT(*) FROM rmc_self WHERE office='shared'", default=0) or 0
    except Exception:                                    # noqa: BLE001 - no rmc_self table
        out("no rmc_self table yet (finder.rmc_self has not scanned): nothing to probe")
        return {"error": "no rmc_self"}
    picked = offices_queue(ctx, {**c, "offices": ["shared"]}, max(1, offices), probed=set(), spread=True)
    out(f"Shared offices (3+ block companies, no agent named): {total:,} ({blocks:,} block companies); probing "
        f"{len(picked)} spread across them (biggest to smallest)")
    calls, named, results, cands = 0, 0, {}, {}
    t0 = time.monotonic()
    for o in picked:
        found, n, result = probe_office(ctx, o, get=get)
        calls += n
        results[result] = results.get(result, 0) + 1
        named += 1 if found else 0
        for cand in found:
            cands.setdefault(key_of(cand), {**cand, "blocks": o["blocks"]})
    out(f"  {calls} Companies House calls ({time.monotonic() - t0:.0f} s); offices with a candidate agent: "
        f"{named}/{len(picked)}")
    for k, v in sorted(results.items(), key=lambda kv: -kv[1]):
        out(f"    {v:4}  {k}")
    kn = {}
    new = []
    for k, cand in cands.items():
        why = known(ctx, store, cand)
        if why:
            kn[why] = kn.get(why, 0) + 1
        else:
            new.append(cand)
    out(f"  candidate agents: {len(cands)}; already ours: {sum(kn.values())} "
        f"({', '.join(f'{k} {v}' for k, v in kn.items()) or '-'}); NEW: {len(new)}")
    sites = []
    for cand in new[:sample]:
        site = look(ctx, cand["name"], cand["company_no"], cand["postcode"])
        if site:
            from ..db import norm_domain
            sites.append(norm_domain(site))
    looked = min(len(new), sample)
    hit = len(sites) / looked if looked else 0.0
    scale = (total / len(picked)) if picked else 0.0
    est_new = round(len(new) * scale)
    est_sites = round(est_new * hit)
    out(f"  websites found for {len(sites)}/{looked} new candidates ({hit:.0%})")
    out(f"EXPECTED (all {total:,} shared offices, ~{total * 1.2:,.0f} calls once): ~{est_new:,} new candidate agents, "
        f"~{est_sites:,} new firms with a website, ~{round(est_sites * FORM_RATE):,} form-capable at {FORM_RATE:.1%}")
    out(f"sample (domains only, {len(sites)}):")
    for d in sites[:sample]:
        out(f"  {d}")
    return {"offices": len(picked), "calls": calls, "named": named, "candidates": len(cands), "new": len(new),
            "sites": len(sites), "est_new": est_new, "est_sites": est_sites}


def report(db) -> str:
    lines = [f"Block companies' corporate secretaries -> managing agents (source '{SOURCE}')"]
    try:
        r = db.one("SELECT COUNT(*) n, SUM(found IS NOT NULL) named, SUM(calls) calls FROM block_secretary_offices")
        lines.append(f"Offices probed: {r['n'] or 0:,}, agent named at {r['named'] or 0:,}, calls {r['calls'] or 0:,}")
        for x in db.all("SELECT state, result, COUNT(*) n FROM block_secretaries GROUP BY state, result "
                        "ORDER BY n DESC"):
            lines.append(f"  {x['n']:6,}  {x['state']}: {x['result'] or '-'}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{x['status']} {x['n']}" for x in st) or "none"))
    except Exception:                                    # noqa: BLE001
        lines.append("  nothing yet (off until config/limits.yaml finder.block_secretaries.enabled)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.block_secretaries",
                                 description="Read-only dry run: corporate secretaries of block companies.")
    ap.add_argument("--report", action="store_true", help="dry run (default) + what the source holds")
    ap.add_argument("--offices", type=int, default=60, help="shared offices to probe (<= 2 calls each, max 150)")
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    if not getattr(ctx.settings, "companies_house_key", None):
        print("no Companies House key: dry run not possible")
    else:
        measure(ctx, offices=max(1, min(150, a.offices)))
    print(report(ctx.db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
