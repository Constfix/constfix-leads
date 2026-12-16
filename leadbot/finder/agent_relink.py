"""Lost managing agents (LEAD3 16 Dec; research R2 card A1, 'block-agent rescue').

Residents' block companies (SIC 98000) are registered "care of" their managing agent; agents.py counts them per agent
(ch_agents). Small block managers for residents' companies are exactly Ray's real clients (GPPM, Barosa, Denar). Live
16 Dec (diag lead3-r-1): 212 agents run 3+ block companies and have been looked up, but only 56 are linked to a firm;
156 have no firm row - and some of those ARE in firms, unlinked (Neil Douglas Block Management 131 blocks and Common
Ground 125 are verified form leads: same company number), so they get no block boost (agents.boost_verified) and the
checker's managing-agent proof (namepostcode.agent_decide) can't see their blocks.

Each lost agent (3+ blocks, looked up before, no firm) is handled ONCE (ch_agents.relink records how):
1. Link, free and offline, to a firm we already have:
   - company number: the agent's own register row (ch_bulk, same name) has the number of a firm;
   - website: the site the agent's lookup found is a firm's domain (Store.add had refused it as a duplicate);
   - name + postcode: a firm's name starts with the agent's name AND its postcode is the agent's office postcode
     (where its block companies are registered care of it) or its company's registered postcode. A name alone is
     never enough (short labels: 'SEM', 'STREETS' -> 'Streets Ahead').
   Never an excluded name (suppression / chains): those are skipped, not linked.
2. Otherwise one website lookup with the normal free finder (guess.LookupPool: robots, per-host gap, time box), with
   proof by company number (its register row, else one Companies House name search inside the usual allowance) or
   by postcode - the agent's office postcode where its block companies are registered (its own registered postcode
   when that is the same office). Found -> Store.add into the normal checker (source 'agent_relink', segment core,
   firm_type 'managing agent (N block companies care of it)', the block numbers as hints). Accountants, solicitors,
   registrars and other registered-office services are skipped by name.
At most finder.agent_relink_per_day lookups a day (code default PER_DAY; 0 = off), biggest agents first; linking is
free and not capped. Read-only report (allowlisted for live diagnostics):
    python -m leadbot.finder.agent_relink --report [--top 30]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import timedelta

from ..db import norm_domain
from . import companies_house as chm
from .agents import NOT_AGENT, akey, clean_label, ensure_table as agents_table, hints_of
from .store import Store, _contains, homepage, name_tokens, norm_company_no, registrable

SOURCE = "agent_relink"
MIN_BLOCKS = 3
PER_DAY = 51                   # website lookups a day (tunable finder.agent_relink_per_day; 0 = off). Lead 16 Dec:
                               # 25 + card B's 26 (rmc_self.agent_firms is spent: live 26 lookups -> 0 verified)
RUN_EVERY_MIN = 30             # the free link pass and the lookups at most this often (ch_bulk.discover runs often)
COLUMNS = (("relink", "TEXT"), ("relink_at", "TEXT"))
GOOD = ("verified", "contacted", "replied", "approved")
# Registered-office services that are not managing agents (agents.NOT_AGENT has accountants, solicitors, secretaries,
# formations ...): registrars, '... accounts', 'the directors'; an LLP with no property word is a law / accountancy
# firm (live: Bishop & Sewell, Hillier Hopkins, Rayner Essex, William Sturges, Price Bailey, Weightmans ...).
NOT_AGENT_MORE = re.compile(r"(?i)\b(?:registrars?|accounts|the directors|business cent(?:re|er))\b")
LLP = re.compile(r"(?i)\bl\.?l\.?p\b")
PROPERTY_WORD = re.compile(r"(?i)\b(?:propert\w*|estates?|management|managing|lettings?|block|blocks|residential|"
                           r"homes|housing|surveyors?|leasehold)\b")


def ensure(ctx) -> None:
    agents_table(ctx)
    have = {r["name"] for r in ctx.db.all("PRAGMA table_info(ch_agents)")}
    for col, decl in COLUMNS:
        if col not in have:
            ctx.db.execute(f"ALTER TABLE ch_agents ADD COLUMN {col} {decl}")


def per_day(ctx) -> int:
    try:
        return max(0, int(ctx.tunables.get("finder", "agent_relink_per_day", default=PER_DAY)))
    except (TypeError, ValueError, AttributeError):
        return PER_DAY


def not_agent(label: str) -> str | None:
    if NOT_AGENT.search(label) or NOT_AGENT_MORE.search(label):
        return "not a managing agent (accountant / solicitor / registered-office service)"
    if LLP.search(label) and not PROPERTY_WORD.search(label):
        return "not a managing agent (an LLP with no property word: law / accountancy firm)"
    return None


def _pc(pc: str | None) -> str:
    return re.sub(r"\s+", "", (pc or "").upper())


def _pc_show(pc: str) -> str:
    """'RG11AA' -> 'RG1 1AA' (as sites print it; the proof check ignores spaces anyway)."""
    return pc[:-3] + " " + pc[-3:] if len(pc) > 4 else pc


def _blocked(store: Store, name: str | None) -> bool:
    """Store.name_blocked, also across a plural 's' ('MANAGED PARTNERSHIP' vs the excluded 'Managed Partnerships'):
    an excluded firm is never linked, looked up or added."""
    if store.name_blocked(name):
        return True
    stem = lambda toks: tuple(t[:-1] if len(t) > 3 and t.endswith("s") else t for t in toks)   # noqa: E731
    mine = stem(name_tokens(name or ""))
    return any(_contains(mine, stem(b)) for b in store.bad_names)


_PLAIN = {"and", "the", "co", "ltd", "limited", "llp", "plc", "group", "uk", "partners", "partner", "partnership",
          "associates", "sons", "son", "consultants", "consultancy", "solutions", "investments", "developments",
          "essex", "kent", "surrey", "sussex", "middlesex", "herts", "hertfordshire", "berkshire", "bucks",
          "buckinghamshire", "hampshire", "thames", "city", "county", "counties", "home", "house", "estate"}


def _close_to_excluded(store: Store, db, label: str) -> str | None:
    """Before a website lookup, stricter than _blocked (R2: many big agents are clients or exclusions): an excluded
    name whose distinctive words all appear in the label ('BLUE CRYSTAL RESIDENTIAL' vs the excluded 'Blue Crystal
    Property Management'), or a domain the name would be looked up on that is an excluded domain or its hyphen twin
    (Axe, Strangford, Parkgate-Aspen are excluded by domain only). Over-blocking only costs a lookup."""
    from ..checker.rules import suppressed_domain
    from .guess import PLACES, candidates
    from .store import _GENERIC
    stem = lambda t: t[:-1] if len(t) > 3 and t.endswith("s") else t      # noqa: E731
    plain = _GENERIC | _PLAIN | PLACES
    mine = {stem(t) for t in name_tokens(label)}
    for b in store.bad_names:
        distinct = {stem(t) for t in b if t not in plain and stem(t) not in plain and len(t) >= 3}
        if distinct and distinct <= mine:
            return "excluded name (" + " ".join(b) + ")"
    for d in candidates(label)[:12]:
        if suppressed_domain(db, d):
            return f"excluded domain ({d})"
    return None


def office_postcodes(db) -> dict[str, Counter]:
    """agent key -> postcodes of the block companies registered care of it (= the agent's office), most used first.
    A name variant folded into an agent (agent_fold: merged_into) counts for that agent."""
    merged = {}
    try:
        merged = {r["key"]: r["merged_into"] for r in db.all("SELECT key, merged_into FROM ch_agents "
                                                              "WHERE merged_into IS NOT NULL AND merged_into != ''")}
    except Exception:                   # noqa: BLE001 - an older table without merged_into (read-only report)
        pass
    out: dict[str, Counter] = defaultdict(Counter)
    for r in db.all("SELECT care_of, postcode FROM ch_bulk WHERE sic=? AND care_of IS NOT NULL AND care_of != '' "
                    "AND postcode IS NOT NULL AND postcode != ''", (chm.RMC,)):
        k = akey(clean_label(r["care_of"]))
        if k:
            out[merged.get(k, k)][_pc(r["postcode"])] += 1
    return out


def candidates(db) -> list:
    """Agents with MIN_BLOCKS+ block companies, looked up before (state 'done'), with no firm, not handled yet."""
    has_relink = "relink" in {r["name"] for r in db.all("PRAGMA table_info(ch_agents)")}
    return db.all("SELECT * FROM ch_agents WHERE state='done' AND firm_id IS NULL AND blocks >= ? "
                  + ("AND relink IS NULL " if has_relink else "") + "ORDER BY blocks DESC, key", (MIN_BLOCKS,))


def _key_of(name: str | None) -> str:
    """Name key without bracketed parts: 'Sorrell (HVG Sorrell)' -> 'sorrell', 'PMUK (Property Manager UK)' -> 'pmuk'."""
    return akey(re.sub(r"\([^)]*\)", " ", name or "")) or akey(name)


class _Firms:
    """The firms table, read once: by company number, by domain, and by the first word of the name key."""

    def __init__(self, db):
        self.by_no: dict[str, list] = defaultdict(list)
        self.by_dom: dict[str, list] = defaultdict(list)
        self.by_word: dict[str, list] = defaultdict(list)
        for f in db.all("SELECT id, name, domain, postcode, company_no, status, channel FROM firms"):
            no = norm_company_no(f["company_no"])
            if no:
                self.by_no[no].append(f)
            if f["domain"]:
                self.by_dom[f["domain"]].append(f)
            for k in {_key_of(f["name"]), akey(f["name"])}:
                if k:
                    self.by_word[k.split()[0]].append(f)

    @staticmethod
    def _uniq(rows: list) -> list:
        seen, out = set(), []
        for f in sorted(rows, key=lambda f: (f["status"] not in GOOD, f["id"])):
            if f["id"] not in seen:
                seen.add(f["id"])
                out.append(f)
        return out

    @staticmethod
    def _best(rows: list):
        return _Firms._uniq(rows)[0] if rows else None

    def companies(self, nos) -> list:
        return self._uniq([f for no in {norm_company_no(n) for n in nos} if no for f in self.by_no.get(no, [])])

    def company(self, nos) -> object | None:
        hits = self.companies(nos)
        return hits[0] if hits else None

    def domain(self, site: str | None):
        d = norm_domain(homepage(site or "") or "")
        if not d:
            return None
        return self._best(self.by_dom.get(d, []) + (self.by_dom.get(registrable(d), []) if registrable(d) != d else []))

    def _named(self, key: str) -> list:
        return self.by_word.get(key.split()[0], []) if key else []

    def exact(self, key: str) -> list:
        """Firms whose name key (brackets left out) is exactly the agent's."""
        return self._uniq([f for f in self._named(key) if key in (_key_of(f["name"]), akey(f["name"]))])

    def prefix_postcode(self, key: str, pcs: set[str]):
        hits = [f for f in self._named(key)
                if (_key_of(f["name"]) == key or _key_of(f["name"]).startswith(key + " ")
                    or akey(f["name"]).startswith(key + " ")) and _pc(f["postcode"]) in pcs]
        return self._uniq(hits)

    def prefix_tail(self, key: str) -> list:
        """'sem' -> 'SEM PROPERTY MANAGEMENT LIMITED' (the rest only business words), or the agent's label carrying
        an address tail after the firm's name; never 'STREETS' -> 'Streets Ahead' ('ahead' is no business word)."""
        from .agent_fold import TAIL_OK
        out = []
        for f in self._named(key):
            fk = _key_of(f["name"])
            if not fk or fk == key:
                continue
            if fk.startswith(key + " ") and set(fk[len(key) + 1:].split()) <= TAIL_OK:
                out.append(f)
            elif key.startswith(fk + " ") and (len(fk.split()) >= 2 or _distinct_word(fk)):
                out.append(f)
        return self._uniq(out)


def _distinct_word(key: str) -> bool:
    """A one-word name that tells a firm apart: 4+ letters, not a common word ('trinity', 'premier', 'city' ...)."""
    from .agent_fold import COMMON
    return len(key.split()) == 1 and len(key) >= 4 and key not in COMMON


def _area(pc: str | None) -> str | None:
    m = re.match(r"^\s*([A-Z]{1,2})\d", (pc or "").upper())
    return m.group(1) if m else None


def company_rows(db, key: str) -> list:
    return db.all("SELECT company_no, name, postcode, post_town FROM ch_bulk WHERE name_norm=? AND sic != ? "
                  "ORDER BY company_no", (key, chm.RMC))


def decide(a, store: Store, firms: _Firms, offices: dict, db) -> dict:
    """What to do with one lost agent (no network). -> {'do': 'link'|'skip'|'look', ...}
    Link ladder (R2 round 2, Q4), the first step that finds exactly ONE firm wins, two or more = ambiguous (skip):
    company number (its own register rows) -> website -> exact name -> name + office postcode -> name + business
    words only, with an area guard (the firm's postcode area is one of the agent's, or its company number is one of
    the agent's rows; a one-word name of under 4 letters or a common word needs that guard and nothing less)."""
    label = a["label"] or ""
    if _blocked(store, label):
        return {"do": "skip", "why": "excluded name"}
    why = not_agent(label)
    if why:
        return {"do": "skip", "why": why}
    key = a["key"]
    rows = company_rows(db, key)
    office = offices.get(key) or Counter()
    pcs = set(office) | {_pc(r["postcode"]) for r in rows if r["postcode"]}
    try:
        areas = set(json.loads(a["areas"] or "[]"))
    except (ValueError, TypeError):
        areas = set()
    areas |= {x for x in (_area(p) for p in pcs) if x}
    nos = {norm_company_no(r["company_no"]) for r in rows} - {None}
    steps = [("company number", lambda: firms.companies(nos)),
             ("website", lambda: [f for f in [firms.domain(a["site"])] if f] if a["site"] else []),
             ("exact name", lambda: firms.exact(key)),
             ("name + postcode", lambda: firms.prefix_postcode(key, pcs) if pcs else []),
             ("name + area", lambda: [f for f in firms.prefix_tail(key)
                                      if _area(f["postcode"]) in areas or norm_company_no(f["company_no"]) in nos])]
    for how, find in steps:
        hits = find()
        if len(hits) > 1:
            return {"do": "skip", "why": f"ambiguous: {len(hits)} firms by {how}",
                    "firms": [f["id"] for f in hits[:5]]}
        if hits:
            f = hits[0]
            if _blocked(store, f["name"]):
                return {"do": "skip", "why": "the matching firm is an excluded name"}
            return {"do": "link", "firm": f, "how": how}
    why = _close_to_excluded(store, db, label)
    if why:
        return {"do": "skip", "why": why}
    if a["site"] and not store.domain_new(norm_domain(homepage(a["site"]) or "")):
        return {"do": "skip", "why": "its website is known but can't be added (excluded / contacted before)"}
    # the agent's own company row: the one at its office if there are several (two 'STERLING ESTATES MANAGEMENT')
    row = next((r for r in rows if _pc(r["postcode"]) in office), rows[0] if rows else None)
    return {"do": "look", "row": row, "office": [p for p, _ in office.most_common(3)]}


def _proof_postcode(rec_pc: str | None, office: list[str]) -> str | None:
    """The postcode the website must show: the company's registered postcode when that is the agent's office, else
    the office (where its block companies are registered care of it), else the registered postcode."""
    from ..virtual_offices import is_virtual_office
    if rec_pc and _pc(rec_pc) in office:
        return rec_pc
    for p in office:
        if not is_virtual_office(_pc_show(p)):
            return _pc_show(p)
    return rec_pc


def _mark(ctx, key: str, what: str, firm_id: int | None = None, site: str | None = None) -> None:
    ctx.db.execute("UPDATE ch_agents SET relink=?, relink_at=datetime('now'), firm_id=COALESCE(?, firm_id), "
                   "site=COALESCE(?, site) WHERE key=?", (what[:120], firm_id, site, key))
    if firm_id:                      # BLOCKLINE: how the link stands for the Companies House line (strict or not)
        record_link(ctx.db, key, firm_id, "relink: " + what.removeprefix("linked: "))


def run(ctx, store: Store, max_new: int, workers: int = 8) -> list[int]:
    """Link lost agents to firms we have (free), then up to today's allowance of website lookups. -> new firm ids."""
    from . import guess
    from .gap import agent_company
    cap = per_day(ctx)
    last = ctx.db.kv_get("agent_relink_at")
    now = ctx.now()
    if last and last > (now - timedelta(minutes=RUN_EVERY_MIN)).isoformat():
        return []
    full_key = f"agent_relink_full:{now.date()}"
    if ctx.db.kv_get(full_key):                      # today's lookups used and every link / skip already made
        return []
    ensure(ctx)
    rows = candidates(ctx.db)
    if not rows:
        return []
    ctx.db.kv_set("agent_relink_at", now.isoformat())
    firms, offices = _Firms(ctx.db), office_postcodes(ctx.db)
    day_key = f"agent_relink_used:{now.date()}"
    used = int(ctx.db.kv_get(day_key, "0") or 0)
    stats = Counter()
    ids: list[int] = []

    def handle(meta, g) -> None:                     # one finished lookup (caller's thread)
        a, name, no, rec_pc, town, proof_pc = meta
        stats["looked"] += 1
        if not g.site:
            _mark(ctx, a["key"], f"looked: no site ({g.reason})"[:120])
            return
        if guess.trades_elsewhere(g.hints):
            _mark(ctx, a["key"], "looked: site skipped (works elsewhere)", site=g.site)
            return
        if (g.hints or {}).get("captcha") and not guess.captcha_site_ok(g.hints):
            _mark(ctx, a["key"], "looked: site behind a bot wall / challenge page (never kept)")
            return
        if (g.hints or {}).get("captcha"):           # still an email lead (R2 round 2): the checker picks email or none
            stats["kept_captcha"] += 1
            ctx.db.log_event("agent_site_kept_captcha", None, "ch_agents",
                             {"key": a["key"], "blocks": a["blocks"], "site": g.site})
        stats["found"] += 1
        fid = store.add(name=name, website=g.site, source=SOURCE, keyword=SOURCE, segment="core",
                        firm_type=f"managing agent ({a['blocks']} block companies care of it)", area=town,
                        postcode=rec_pc, company_no=no, hints={**(g.hints or {}), **hints_of(a),
                                                               "found_by": "lost managing agent (relink)"},
                        evidence={"proof": g.proof, "how": g.reason, "agent": a["label"], "blocks": a["blocks"],
                                  "proof_postcode": proof_pc})
        if fid:
            ids.append(fid)
            _mark(ctx, a["key"], "found", fid, g.site)
            ctx.db.log_event("agent_relinked", fid, "ch_agents", {"key": a["key"], "blocks": a["blocks"],
                                                                  "how": "website found", "site": g.site})
            return
        f = firms.domain(g.site)                     # the site is already a firm (another source found it first)
        if f and not _blocked(store, f["name"]):
            stats["linked"] += 1
            _mark(ctx, a["key"], "linked: website", f["id"], g.site)
            ctx.db.log_event("agent_relinked", f["id"], "ch_agents", {"key": a["key"], "blocks": a["blocks"],
                                                                      "how": "website"})
        else:
            _mark(ctx, a["key"], "looked: site not added (excluded / contacted before / known)", site=g.site)

    pool = guess.LookupPool(ctx, workers)
    try:
        for a in rows:
            if store.halt:
                break
            d = decide(a, store, firms, offices, ctx.db)
            if d["do"] == "skip":
                stats["skipped"] += 1
                _mark(ctx, a["key"], "skip: " + d["why"])
                continue
            if d["do"] == "link":
                stats["linked"] += 1
                _mark(ctx, a["key"], f"linked: {d['how']}", d["firm"]["id"])
                ctx.db.log_event("agent_relinked", d["firm"]["id"], "ch_agents",
                                 {"key": a["key"], "blocks": a["blocks"], "how": d["how"]})
                continue
            if used >= cap or not pool.room(lambda: max_new - len(ids), handle):
                stats["waiting"] += 1                # today's allowance used / enough firms: another day
                continue
            r = d["row"]
            co = ({"name": r["name"], "no": r["company_no"], "postcode": r["postcode"], "town": r["post_town"]}
                  if r is not None else agent_company(ctx, store, a["label"]))
            no = norm_company_no(co.get("no"))
            if no and firms.company([no]):               # the Companies House search named a firm we have
                f = firms.company([no])
                if _blocked(store, f["name"]):
                    stats["skipped"] += 1
                    _mark(ctx, a["key"], "skip: the matching firm is an excluded name")
                elif (akey(f["name"]) or "-").split()[0] != a["key"].split()[0]:
                    stats["skipped"] += 1                # a search hit of another company: no link, no lookup
                    _mark(ctx, a["key"], "skip: its company number belongs to another firm we have")
                else:
                    stats["linked"] += 1
                    _mark(ctx, a["key"], "linked: company number (Companies House search)", f["id"])
                    ctx.db.log_event("agent_relinked", f["id"], "ch_agents",
                                     {"key": a["key"], "blocks": a["blocks"], "how": "company number (search)"})
                continue
            name = co.get("name") or a["label"]
            why = "excluded name" if _blocked(store, name) else _close_to_excluded(store, ctx.db, name)
            if why:                                      # the register / search name is an excluded firm
                stats["skipped"] += 1
                _mark(ctx, a["key"], "skip: " + why)
                continue
            proof_pc = _proof_postcode(co.get("postcode"), d["office"])
            alts = [a["label"]] if akey(a["label"]) != akey(name) else []
            used += 1
            ctx.db.kv_set(day_key, str(used))
            _mark(ctx, a["key"], "looking")              # once: a crash part-way never looks it up again
            pool.start((name, no, proof_pc, alts), (a, name, no, co.get("postcode"), co.get("town"), proof_pc))
        pool.drain(handle)
    finally:
        pool.close()
    stats["new"] = len(ids)
    stats["left"] = len(candidates(ctx.db))
    if used >= cap and not store.halt:
        ctx.db.kv_set(full_key, "1")                 # the rest wait for tomorrow's allowance
    ctx.db.log_event("agent_relink_run", source="ch_agents", data=dict(stats))
    return ids


# ---------------------------------------------------------------- one firm -> its agent (strict; BLOCKLINE 16 Dec)
# Research R1 round 8 (1): Fowler & Spenceley (3 block companies) got no Companies House line - the firm was found,
# checked and sent a form within ~1 minute, but the agent -> firm link was only written by the next agents run
# (~70 min later); 0 of 431 sends carried the line. The checker now links the agent as soon as its corporate step has
# proved the company, and the writer asks the same matcher when no link exists yet. Strict, like decide() above but
# never a name alone:
#   - company number: the agent's own register row (ch_bulk, not a block company, same name key as the agent) has the
#     firm's proved company number (two companies with the agent's name: only the one at the agent's office);
#   - exact name + office postcode: the firm's name (or its registered name) is exactly the agent's name key AND a
#     block company is registered care of the agent at the firm's registered / site postcode (virtual offices never
#     count);
#   - exact name + registered postcode: the same exact name AND the agent's own company (the ONE register row with
#     exactly that name) is registered at the firm's registered / site postcode.
# An agent already linked to another firm is left alone (and not used) unless that firm has the same company number.
STRICT_NUMBER, STRICT_POSTCODE = "company number", "name + office postcode"
STRICT_REGISTERED = "name + registered postcode"


def _col(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def _main_row(db, key: str):
    """The agent's current ch_agents row: a stale / merged row -> the agent it was folded into (agent_fold)."""
    r = db.one("SELECT * FROM ch_agents WHERE key=?", (key,)) if key else None
    for _ in range(3):
        if r is None or r["state"] not in ("stale", "merged"):
            break
        into = _col(r, "merged_into")
        r = db.one("SELECT * FROM ch_agents WHERE key=?", (into,)) if into else None
    return None if r is None or r["state"] in ("stale", "merged") else r


def _office_hit(db, key: str, pcs: set[str]) -> str | None:
    """One of `pcs` (no spaces, upper case) where a block company is registered care of this agent (or of a name
    variant folded into it); None if there is none."""
    pcs = {p for p in pcs if p}
    if not pcs:
        return None
    keys = {key}
    try:
        keys |= {r["key"] for r in db.all("SELECT key FROM ch_agents WHERE merged_into=?", (key,))}
    except Exception:                   # noqa: BLE001 - an older table without merged_into
        pass
    forms = sorted({f for p in pcs for f in (p, _pc_show(p))})      # as the register prints it ('SS4 1AL') or not:
    ph = ",".join("?" * len(forms))                                  # the postcode index answers, no table scan
    for r in db.all(f"SELECT care_of, postcode FROM ch_bulk WHERE postcode IN ({ph}) AND sic=? AND care_of IS NOT NULL "
                    "AND care_of != ''", (*forms, chm.RMC)):
        if akey(clean_label(r["care_of"])) in keys:
            return _pc(r["postcode"])
    return None


def firm_postcodes(db, firm, company_no: str | None = None, extra=()) -> set[str]:
    """The firm's registered postcode (its register row; `extra` may carry the one Companies House gave the checker),
    its own postcode and `extra` (site postcodes) - without spaces, virtual offices left out."""
    from ..virtual_offices import is_virtual_office
    pcs = {_pc(p) for p in [_col(firm, "postcode"), *extra] if p}
    no = norm_company_no(company_no or _col(firm, "company_no"))
    if no:
        for r in db.all("SELECT postcode FROM ch_bulk WHERE company_no IN (?, ?)", (no, no.lstrip("0") or no)):
            if r["postcode"]:
                pcs.add(_pc(r["postcode"]))
    return {p for p in pcs if len(p) >= 5 and not is_virtual_office(p)}


def strict_agents(db, firm, company_no: str | None = None, names=(), postcodes=()) -> list[tuple]:
    """[(ch_agents row, how)] for the agents this firm provably IS (see above); [] when there is no ch_agents /
    ch_bulk table. Read-only."""
    try:
        db.one("SELECT 1 FROM ch_agents LIMIT 1")
        db.one("SELECT 1 FROM ch_bulk LIMIT 1")
    except Exception:                   # noqa: BLE001 - tables not made yet: nothing to match
        return []
    fid = _col(firm, "id")
    no = norm_company_no(company_no or _col(firm, "company_no"))
    found: dict[str, tuple] = {}
    if no:
        for reg in db.all("SELECT name_norm, postcode FROM ch_bulk WHERE company_no IN (?, ?) AND sic != ?",
                          (no, no.lstrip("0") or no, chm.RMC)):
            a = _main_row(db, reg["name_norm"] or "")
            if a is None or a["key"] in found:
                continue
            same = {norm_company_no(r["company_no"]) for r in company_rows(db, reg["name_norm"])} - {None}
            if len(same) > 1 and not _office_hit(db, a["key"], {_pc(reg["postcode"])}):
                continue                # two companies with the agent's name: only the one at its office
            found[a["key"]] = (a, STRICT_NUMBER)
    pcs = firm_postcodes(db, firm, no, postcodes)
    keys = []
    for n in [_col(firm, "name"), *names]:
        for k in (akey(n), _key_of(n)):
            if k and k not in keys:
                keys.append(k)
    for k in keys:
        a = _main_row(db, k)
        if a is None or a["key"] in found:
            continue
        if _office_hit(db, a["key"], pcs) or (k != a["key"] and _office_hit(db, k, pcs)):
            found[a["key"]] = (a, STRICT_POSTCODE)
            continue
        own = company_rows(db, k)                           # the agent's own company, by exactly its name: only
        if len({norm_company_no(r["company_no"]) for r in own} - {None}) == 1 and \
                any(_pc(r["postcode"]) in pcs for r in own if r["postcode"]):   # one such company, at our postcode
            found[a["key"]] = (a, STRICT_REGISTERED)
    out = []
    for a, how in found.values():
        if not_agent(a["label"] or ""):
            continue
        other = a["firm_id"]
        if other and fid and other != fid:
            o = db.one("SELECT company_no FROM firms WHERE id=?", (other,))
            if not (no and o is not None and norm_company_no(o["company_no"]) == no):
                continue                # linked to another firm: not ours to state or to take
        out.append((a, how))
    return out


def strict_blocks(db, firm) -> int:
    """Block companies care of the agent(s) this firm provably is (writer: the Companies House line before the
    agents job has linked a new firm). 0 when none."""
    try:
        return max((int(a["blocks"] or 0) for a, _ in strict_agents(db, firm)), default=0)
    except Exception:                   # noqa: BLE001 - never stops a message
        return 0


# ---------------------------------------------------------------- how each link stands (lead 16 Dec, release 5)
# The Companies House line states a number to a lead, so it must be provably true: only a link made by the strict
# matcher counts (ch_agents.link_how starts with one of STRICT_HOWS: the checker's link, a link the matcher re-proved),
# or the matcher proving it again when the message is written. Every other link stays (score boost, routing) but
# never produces the line: 'name_only' (the agents job's old name link), 'relink: exact name' / 'relink: name + area'
# (LEAD3's ladder), 'unproved' (an old link nothing can prove now), NULL (written by another path).
STRICT_HOWS = (STRICT_NUMBER, STRICT_POSTCODE, STRICT_REGISTERED)
NAME_ONLY = "name_only"
FLAG_KEY = "ch_agents_link_flags:v1"
_LINK_COL: set[str] = set()


def is_strict_how(how: str | None) -> bool:
    return bool(how) and str(how).startswith(STRICT_HOWS)


def ensure_link_col(db) -> None:
    key = str(getattr(db, "path", id(db)))
    if key in _LINK_COL:
        return
    have = {r["name"] for r in db.all("PRAGMA table_info(ch_agents)")}
    if have and "link_how" not in have:
        db.execute("ALTER TABLE ch_agents ADD COLUMN link_how TEXT")
    if have:
        _LINK_COL.add(key)


def strict_how_for(db, firm, key: str) -> str | None:
    """The strict rule that proves this firm IS the agent `key` (or the agent it was folded into), else None."""
    main = _main_row(db, key)
    want = main["key"] if main is not None else key
    return next((how for a, how in strict_agents(db, firm) if a["key"] == want), None)


def record_link(db, key: str, firm_id: int, fallback: str) -> str:
    """Write how the link of agent `key` to firm `firm_id` stands: the strict rule when the matcher proves it now,
    else `fallback` (never counted by the line). -> the value written."""
    ensure_link_col(db)
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    how = None
    try:
        how = strict_how_for(db, firm, key) if firm is not None else None
    except Exception:                   # noqa: BLE001 - unprovable now: the fallback
        how = None
    value = f"{how} (re-proved)" if how else fallback
    db.execute("UPDATE ch_agents SET link_how=? WHERE key=? AND firm_id=?", (value[:120], key, firm_id))
    return value


def strict_sql(alias: str = "a") -> str:
    """SQL condition: the ch_agents row `alias` is linked by a strict rule (lead 16 Dec: only such links route a firm
    to the email lane or raise its priority; name-only links stay as hints)."""
    return "(" + " OR ".join(f"{alias}.link_how LIKE '{h}%'" for h in STRICT_HOWS) + ")"


def strict_link_blocks(db, firm_id) -> int:
    """Block companies of the agents linked to this firm by a strict rule (0 when none / no column yet)."""
    if not firm_id:
        return 0
    try:
        r = db.one("SELECT MAX(a.blocks) AS b FROM ch_agents a WHERE a.firm_id=? AND a.state NOT IN ('stale', "
                   f"'merged') AND {strict_sql('a')}", (firm_id,))
        return int((r["b"] if r else 0) or 0)
    except Exception:                   # noqa: BLE001 - no table / no link_how column yet
        return 0


def line_blocks(db, firm) -> int:
    """Block companies the Companies House line may state for this firm: agents linked to it by a strict rule, or
    proved by the strict matcher now. A name-only / unproved link never counts. 0 = no line."""
    try:
        ensure_link_col(db)
    except Exception:                   # noqa: BLE001 - read-only database: the column may not exist yet
        pass
    return max(strict_link_blocks(db, _col(firm, "id")), strict_blocks(db, firm))


RECHECK_KEY = "link_recheck:v1:"


def _stored_postcodes(db, fid) -> list[str]:
    """The postcodes the checker read on the firm's own site (its latest 'verified' event), no fetch."""
    r = db.one("SELECT data FROM events WHERE firm_id=? AND type='verified' ORDER BY id DESC LIMIT 1", (fid,))
    try:
        d = json.loads(r["data"]) if r and r["data"] else {}
    except (ValueError, TypeError):
        d = {}
    return [p for p in list(d.get("postcodes") or []) + list(d.get("postcodes_more") or []) if isinstance(p, str)]


def _site_proof(db, firm, key: str, postcodes, numbers) -> str | None:
    """The strict rule proving firm = agent `key` with these site postcodes / company numbers, else None. A number on
    the site counts only when the firm has no proved number of its own or it is that number."""
    main = _main_row(db, key)
    want = main["key"] if main is not None else key
    for a, how in strict_agents(db, firm, None, (), postcodes):
        if a["key"] == want:
            return how
    own = norm_company_no(_col(firm, "company_no"))
    for n in numbers:
        no = norm_company_no(n)
        if not no or (own and no != own):
            continue
        for a, how in strict_agents(db, firm, no):
            if a["key"] == want and how == STRICT_NUMBER:
                return how
    return None


def recheck_name_links(ctx, limit: int = 10, budget_s: float = 120.0) -> dict:
    """Lead 16 Dec (one-off): each 'name_only' link of a MIN_BLOCKS+ agent gets ONE strict re-check - first the
    postcodes the checker already read on the firm's own site (stored, free), then, if they don't prove it, the
    firm's own site read once with the polite crawler (robots, honest user agent): the agent's office / registered
    postcode on it, or the agent's own company number. Proved -> link_how '<rule> (site re-check)' (the line, the
    email lane and the score boost may use it); not proved -> nothing changes. kv link_recheck:v1:<key> = result."""
    import time
    db = ctx.db
    ensure_link_col(db)
    t0 = time.monotonic()
    out = {"looked": 0, "proved": 0, "not_proved": 0, "fetched": 0}
    rows = db.all("SELECT key, blocks, firm_id FROM ch_agents WHERE link_how=? AND blocks >= ? AND firm_id IS NOT NULL "
                  "AND state NOT IN ('stale', 'merged') ORDER BY blocks DESC, key", (NAME_ONLY, MIN_BLOCKS))
    for r in [r for r in rows if not db.kv_get(RECHECK_KEY + r["key"])][:int(limit)]:
        if time.monotonic() - t0 > budget_s:
            break
        out["looked"] += 1
        firm = db.one("SELECT * FROM firms WHERE id=?", (r["firm_id"],))
        how, src = None, ""
        if firm is not None:
            how, src = _site_proof(db, firm, r["key"], _stored_postcodes(db, firm["id"]), ()), "the checker's site read"
            if not how and firm["domain"]:
                from ..checker.site import crawl
                out["fetched"] += 1
                try:
                    site = crawl(ctx.fetcher, firm["website"], firm["domain"], name=firm["name"])
                except Exception:       # noqa: BLE001 - a site that can't be read proves nothing
                    site = None
                if site is not None and site.pages:
                    how = _site_proof(db, firm, r["key"], list(site.postcodes),
                                      [n for n, _q, _u in site.company_numbers])
                    src = "its own site"
        if how:
            value = f"{how} (site re-check)"
            db.execute("UPDATE ch_agents SET link_how=? WHERE key=? AND firm_id=? AND link_how=?",
                       (value, r["key"], r["firm_id"], NAME_ONLY))
            db.log_event("agent_link_rechecked", r["firm_id"], "ch_agents",
                         {"key": r["key"], "blocks": int(r["blocks"] or 0), "how": how, "from": src})
            db.kv_set(RECHECK_KEY + r["key"], f"proved: {how}")
            out["proved"] += 1
        else:
            db.kv_set(RECHECK_KEY + r["key"], "not proved (link stays a name hint)")
            out["not_proved"] += 1
    if out["looked"]:
        db.log_event("agent_link_recheck_run", source="ch_agents", data=out)
    return out


CH_RECHECK_KEY = "link_recheck_ch:v1:"
CH_RECHECK_PER_DAY = 20          # Companies House name searches a day for this (lead 16 Dec: ~20)
CH_CONSUMER = "link_recheck"


def _take_ch(ctx) -> bool:
    """One Companies House call for the link re-check, inside the finder's day allowance (like officers.take_ch_unit):
    counted where the finder counts (finder_used:ch_requests:<day>) and under its own label
    (finder_used:ch_requests:link_recheck:<day>), at most CH_RECHECK_PER_DAY, never once the day's total is used.
    False = no call (also when the count can't be written)."""
    from .store import Store
    db, day = ctx.db, ctx.now().date()
    try:
        daily = int((ctx.tunables.get("finder", default={}) or {}).get(
            "ch_requests_per_day", Store.DEFAULT_DAILY["ch_requests"]) or Store.DEFAULT_DAILY["ch_requests"])
    except (TypeError, ValueError, AttributeError):
        daily = Store.DEFAULT_DAILY["ch_requests"]
    total_key, mine_key = f"finder_used:ch_requests:{day}", f"finder_used:ch_requests:{CH_CONSUMER}:{day}"
    try:
        total, mine = int(db.kv_get(total_key, "0") or 0), int(db.kv_get(mine_key, "0") or 0)
    except (TypeError, ValueError):
        return False
    if mine >= CH_RECHECK_PER_DAY or total >= daily:
        return False
    try:
        db.kv_set(mine_key, str(mine + 1))
        db.kv_set(total_key, str(total + 1))
    except Exception:                   # noqa: BLE001 - a read-only database: no count, no call
        return False
    return True


def recheck_by_company_search(ctx, limit: int = CH_RECHECK_PER_DAY) -> dict:
    """Lead 16 Dec: a name-only link the site re-check could not prove (kv link_recheck:v1 'not proved ...') gets ONE
    Companies House name search for the agent's own company - exactly one ACTIVE corporate company whose name is
    exactly the agent's (= the firm's) name. When its number is the number the checker proved for the firm, the
    company-number rule promotes the link ('company number (CH search)'); otherwise nothing changes. A firm with no
    proved company number can't be decided this way: no call. Calls: _take_ch (own label, <= CH_RECHECK_PER_DAY a day,
    never past the day's total); none left -> waits for the next day. Once per link (kv link_recheck_ch:v1:<key>)."""
    db = ctx.db
    out = {"looked": 0, "searched": 0, "proved": 0, "not_proved": 0, "no_number": 0}
    if not getattr(ctx.settings, "companies_house_key", None):
        return out
    ensure_link_col(db)
    from ..checker import apis
    rows = db.all("SELECT key, label, blocks, firm_id FROM ch_agents WHERE link_how=? AND blocks >= ? AND firm_id IS "
                  "NOT NULL AND state NOT IN ('stale', 'merged') ORDER BY blocks DESC, key", (NAME_ONLY, MIN_BLOCKS))
    for r in rows:
        if out["looked"] >= limit:
            break
        if not (db.kv_get(RECHECK_KEY + r["key"]) or "").startswith("not proved") or db.kv_get(CH_RECHECK_KEY + r["key"]):
            continue                    # the free site re-check first; and each link once
        firm = db.one("SELECT * FROM firms WHERE id=?", (r["firm_id"],))
        own = norm_company_no(firm["company_no"]) if firm is not None else None
        out["looked"] += 1
        if not own:
            out["no_number"] += 1
            db.kv_set(CH_RECHECK_KEY + r["key"], "no proved company number for the firm (no call)")
            continue
        if not _take_ch(ctx):
            out["allowance"] = "used up today"
            break                       # the rest wait for tomorrow's allowance
        try:
            recs = apis.ch_search(ctx, r["label"] or firm["name"])
        except apis.APIError as e:      # Companies House down / refused: try again on a later run
            out["error"] = str(e)[:80]
            break
        out["searched"] += 1
        nos = {norm_company_no(x["number"]) for x in recs
               if apis.is_corporate_record(x) and akey(x["name"]) == r["key"]} - {None}
        if nos == {own}:
            db.execute("UPDATE ch_agents SET link_how=? WHERE key=? AND firm_id=? AND link_how=?",
                       (f"{STRICT_NUMBER} (CH search)", r["key"], r["firm_id"], NAME_ONLY))
            db.log_event("agent_link_rechecked", r["firm_id"], "ch_agents",
                         {"key": r["key"], "blocks": int(r["blocks"] or 0), "how": STRICT_NUMBER,
                          "from": "Companies House search"})
            db.kv_set(CH_RECHECK_KEY + r["key"], f"proved: {STRICT_NUMBER}")
            out["proved"] += 1
        else:
            why = ("no active company with exactly its name" if not nos else
                   "two companies with exactly its name" if len(nos) > 1 else "the firm's number is another company's")
            db.kv_set(CH_RECHECK_KEY + r["key"], f"not proved: {why}")
            out["not_proved"] += 1
    if out["looked"]:
        db.log_event("agent_link_recheck_ch_run", source="ch_agents", data=out)
    return out


def flag_links(ctx, force: bool = False) -> dict | None:
    """Once (kv FLAG_KEY): every existing link with no link_how is judged - proved by the strict matcher now ->
    '<rule> (re-proved)'; the firm's name is exactly the agent's -> 'name_only'; else 'unproved'. Links are kept
    (never deleted or moved); only the line reads the flag. -> counts, or None when already done."""
    db = ctx.db
    if not force and db.kv_get(FLAG_KEY):
        return None
    ensure_link_col(db)
    out = {"strict": 0, NAME_ONLY: 0, "unproved": 0}
    for r in db.all("SELECT a.key, a.firm_id, f.name FROM ch_agents a JOIN firms f ON f.id=a.firm_id "
                    "WHERE a.link_how IS NULL AND a.state NOT IN ('stale', 'merged')"):
        named = r["key"] in {akey(r["name"]), _key_of(r["name"])}
        v = record_link(db, r["key"], r["firm_id"], NAME_ONLY if named else "unproved")
        out["strict" if is_strict_how(v) else v] += 1
    db.kv_set(FLAG_KEY, ctx.now().isoformat())
    db.log_event("agent_links_flagged", source="ch_agents", data=out)
    return out


def link_at_check(ctx, firm, company_no: str | None = None, names=(), postcodes=()) -> list[dict]:
    """The checker's corporate step proved the firm's company: link the agent rows it provably is to the firm now
    (ch_agents.firm_id; a 'new' agent is marked done so it is not looked up again). -> [{key, blocks, how}]"""
    fid = _col(firm, "id")
    if not fid:
        return []
    ensure_link_col(ctx.db)
    out = []
    for a, how in strict_agents(ctx.db, firm, company_no, names, postcodes):
        item = {"key": a["key"], "blocks": int(a["blocks"] or 0), "how": how}
        if a["firm_id"] == fid:
            if not is_strict_how(_col(a, "link_how")):          # an old name-only / unproved link, proved now
                ctx.db.execute("UPDATE ch_agents SET link_how=? WHERE key=? AND firm_id=?",
                               (f"{how} (check)", a["key"], fid))
            out.append({**item, "already": True})
            continue
        if a["firm_id"]:
            continue                    # the same company's other firm row keeps it
        cur = ctx.db.execute("UPDATE ch_agents SET firm_id=?, link_how=?, state=CASE WHEN state='new' THEN 'done' "
                             "ELSE state END, done_at=COALESCE(done_at, datetime('now')) WHERE key=? AND firm_id IS NULL",
                             (fid, f"{how} (check)", a["key"]))
        if cur.rowcount:
            ctx.db.log_event("agent_relinked", fid, "ch_agents", {"key": a["key"], "blocks": item["blocks"],
                                                                  "how": f"{how} (check)"})
            out.append(item)
    return out


# ---------------------------------------------------------------- read-only report
class _NoTunables:
    def get(self, *keys, default=None):
        return default


class _RO:
    """A read-only database (audit.RODB) with the one DB helper Store's checks use."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, k):
        return getattr(self._db, k)

    def is_suppressed(self, kind: str, value: str | None) -> bool:
        from ..db import DB
        return DB.is_suppressed(self, kind, value)


def report_lines(db, top: int = 30, cap: int | None = None) -> list[str]:
    from datetime import datetime, timezone
    from types import SimpleNamespace
    if not hasattr(db, "is_suppressed"):
        db = _RO(db)
    store = Store(SimpleNamespace(db=db, tunables=_NoTunables(), limits=_NoTunables(),
                                  now=lambda: datetime.now(timezone.utc)))
    firms, offices = _Firms(db), office_postcodes(db)
    rows = candidates(db)
    plan = [(a, decide(a, store, firms, offices, db)) for a in rows]
    by = Counter(d["do"] for _, d in plan)
    links = Counter(d["how"] for _, d in plan if d["do"] == "link")
    skips = Counter(d["why"].split(" (")[0] for _, d in plan if d["do"] == "skip")
    looks = [(a, d) for a, d in plan if d["do"] == "look"]
    with_row = sum(1 for _, d in looks if d["row"] is not None)
    tot = db.one("SELECT COUNT(*) n, SUM(firm_id IS NOT NULL) linked, SUM(blocks) blocks FROM ch_agents "
                 "WHERE blocks >= ? AND state NOT IN ('stale', 'merged')", (MIN_BLOCKS,))
    out = [f"Managing agents with {MIN_BLOCKS}+ block companies: {tot['n']} ({tot['blocks'] or 0} blocks), "
           f"{tot['linked'] or 0} linked to a firm.",
           f"Lost (looked up before, no firm, not handled yet): {len(rows)} agents, "
           f"{sum(int(a['blocks'] or 0) for a in rows)} blocks.",
           f"  link to a firm we have (free): {by['link']} - " +
           (", ".join(f"{k} {v}" for k, v in links.most_common()) or "none"),
           f"  skip: {by['skip']} - " + (", ".join(f"{k} {v}" for k, v in skips.most_common()) or "none"),
           f"  website look-up: {by['look']} ({with_row} with their own register row: number + postcode; "
           f"{by['look'] - with_row} need one Companies House name search), at most "
           f"{PER_DAY if cap is None else cap} a day"]
    try:                                 # gap.agent_websites: Brave look-ups for 5+ block agents still without a site
        waiting = db.scalar("SELECT COUNT(*) FROM ch_agents WHERE state='done' AND firm_id IS NULL AND "
                            "COALESCE(site,'')='' AND blocks >= 5 AND NOT EXISTS (SELECT 1 FROM kv WHERE "
                            "kv.key = 'gap_agent:' || ch_agents.key)", default=0)
        g = db.one("SELECT COUNT(*) n, SUM(value NOT IN ('none', 'skipped')) found FROM kv WHERE key LIKE 'gap_agent:%'")
        out.append(f"Brave look-up for 5+ block agents (gap step, 10 a day, its units kept back daily): {waiting} "
                   f"waiting; done so far {g['n'] or 0}, a site for {g['found'] or 0}.")
    except Exception:                    # noqa: BLE001
        pass
    try:
        done = db.all("SELECT relink, COUNT(*) n, SUM(blocks) b FROM ch_agents WHERE relink IS NOT NULL "
                      "GROUP BY 1 ORDER BY 2 DESC")
    except Exception:                    # noqa: BLE001 - the column comes with the first run
        done = []
    if done:
        out.append("Handled so far: " + "; ".join(f"{r['relink']} {r['n']} ({r['b']} blocks)" for r in done[:12]))
        st = db.all("SELECT f.status, COALESCE(f.channel, '-') ch, COUNT(*) n FROM ch_agents a JOIN firms f "
                    "ON f.id=a.firm_id WHERE a.relink IS NOT NULL AND a.relink NOT LIKE 'skip%' GROUP BY 1, 2 "
                    "ORDER BY 3 DESC")
        out.append("  their firms now: " + (", ".join(f"{r['status']}/{r['ch']} {r['n']}" for r in st) or "none"))
    try:                                 # BLOCKLINE: how the links stand for the Companies House line
        hw = db.all("SELECT link_how, COUNT(*) n FROM ch_agents WHERE firm_id IS NOT NULL AND blocks >= ? AND state "
                    "NOT IN ('stale', 'merged') GROUP BY 1", (MIN_BLOCKS,))
        strict = sum(r["n"] for r in hw if is_strict_how(r["link_how"]))
        rest = ", ".join(f"{r['link_how'] or 'not judged yet'} {r['n']}" for r in hw if not is_strict_how(r["link_how"]))
        out.append(f"Links of {MIN_BLOCKS}+ block agents: strict proof {strict} (the line may state them)"
                   + (f"; no line: {rest}" if rest else ""))
        rc = db.all("SELECT value, COUNT(*) n FROM kv WHERE key LIKE ? GROUP BY 1 ORDER BY 2 DESC", (RECHECK_KEY + "%",))
        if rc:
            out.append("  name-only links re-checked once: " + ", ".join(f"{r['value']} {r['n']}" for r in rc))
        rc = db.all("SELECT value, COUNT(*) n FROM kv WHERE key LIKE ? GROUP BY 1 ORDER BY 2 DESC",
                    (CH_RECHECK_KEY + "%",))
        if rc:
            out.append("  then one Companies House search: " + ", ".join(f"{r['value']} {r['n']}" for r in rc))
    except Exception:                    # noqa: BLE001 - the column comes with the first agents run
        pass
    out += ["", f"Top {top} lost agents (blocks, name -> what relink does):"]
    for a, d in plan[:top]:
        if d["do"] == "link":
            f = d["firm"]
            what = f"link by {d['how']} -> firm {f['id']} {f['name'][:40]} [{f['status']}/{f['channel'] or '-'}]"
        elif d["do"] == "skip":
            what = "skip: " + d["why"]
        else:
            r = d["row"]
            what = ("look up: register row " + r["company_no"] if r is not None else "look up: name search") + \
                   (f", office postcode {_pc_show(d['office'][0])}" if d["office"] else "")
        out.append(f"  {int(a['blocks'] or 0):4}  {(a['label'] or '')[:46]:46}  {what}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.agent_relink",
                                 description="Read-only: lost managing agents and what the relink pass does.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--top", type=int, default=30)
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    for line in report_lines(RODB(st.db_path), max(1, min(a.top, 80))):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
