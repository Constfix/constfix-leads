"""Managing agents ranked by the blocks they run (agent 8's ideas #1 and #2, docs/IDEAS_LEADS.md).

Every residents' management / right-to-manage company (SIC 98000) has a registered office, usually "c/o <its
managing agent>". The bulk file we already load keeps those rows (ch_bulk, sic 98000, care_of), so for free:
- blocks      = block companies registered care of the agent (bigger agent = more repair work);
- new_blocks  = of those, incorporated in the last NEW_DAYS (an agent taking on blocks now);
- gained      = blocks that came to the agent in the last TAKEOVER_DAYS (snapshot diff, ch_bulk.care_changed_on:
                a takeover from another agent, or a block new to a named agent) - it needs contractors now.
The ch_agents table holds one row per agent. Discovery looks agents up in this order (takeovers, then new blocks,
then size) before the ordinary bulk rows, and Store.add carries the numbers as hints (priority.found_priority).
After the checker has verified an agent, boost_verified() multiplies its score (the forms lane picks by score):
x1.15 (1 block) .. x2 (100 blocks), x1.3 with new blocks (x1.5 with a block company set up care of it in the
last 14 days: new_blocks.py, IMP6), x2 after a takeover (60 days); at most x3.
Company names only; no personal data.
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import timedelta

from . import companies_house as chm
from .store import Store, name_tokens

NEW_DAYS = 120
TAKEOVER_DAYS = 60
MIN_BLOCKS = 2              # one-block agents come up through the ordinary bulk rows anyway
PER_RUN = 60                # agents looked up per discovery run (best first)
MAX_BOOST = 3.0
NOT_AGENT = re.compile(r"(?i)\b(?:accountan\w*|accounting|bookkeep\w*|solicitors?|secretar\w*|audit\w*|\w*tax\b|formations?|chartered|"
                       r"registered office|virtual office|company services)\b")

# IMP1 16 Dec (live: 1,133 agents looked up, only 101 found; the biggest - 121, 110, 78, 60, 43 blocks - were lost):
# Companies House 'care of' fields carry the address after the agent's name ("NEIL DOUGLAS BLOCK MANAGEMENT LIMITED
# PORTLAND HOUSE", "SEARS MORGAN PROPERTY MANAGEMENT LTD SUITE A5 KEBBELL HOUSE", "SAFE PROPERTY MANAGEMENT OFFICE",
# "C/O BAXTER LAMBERT"), so the name search and the website guess both failed. clean_label() keeps the firm's name.
_SUFFIX = re.compile(r"(?i)^(.*?\b(?:limited|ltd|llp|plc|cic|l\.?l\.?p))\b\.?(?:\s|$)")
_BUSINESS = {"management", "managements", "estates", "estate", "property", "properties", "lettings", "letting",
             "residential", "services", "associates", "partners", "partnerships", "agents", "agent", "co", "sons",
             "group", "surveyors", "homes", "housing", "managers", "block", "blocks", "realty"}
_ADDRESS = {"house", "hous", "court", "centre", "center", "hub", "park", "drive", "road", "street", "chambers",
            "building", "buildings", "floor", "office", "offices", "room", "suite", "sui", "unit", "flat", "po", "box",
            "hall", "lodge", "yard", "mews", "works", "studio", "studios", "place", "square", "parade", "arcade"}
_JUNK = {"", "flat", "c/o", "c o", "co", "the", "office", "unit", "suite", "room"}


def clean_label(label: str | None) -> str:
    """'AXE BLOCK MANAGEMENT LTD THOMAS HOUSE' -> 'AXE BLOCK MANAGEMENT LTD'; 'JFM BLOCK & ESTATE MANAGEMENT MIDDLESEX
    HOUSE' -> 'JFM BLOCK & ESTATE MANAGEMENT'; 'C/O BAXTER LAMBERT' -> 'BAXTER LAMBERT'; 'FLAT' -> ''."""
    s = re.sub(r"\s+", " ", (label or "").strip())
    s = re.sub(r"(?i)^(?:c\s*/\s*o|c\.o\.|care of)\s+", "", s).strip(" ,.-")
    m = _SUFFIX.match(s + " ")
    if m:
        s = m.group(1).strip()
    else:
        toks = s.split(" ")
        low = [re.sub(r"[^a-z&]", "", t.lower()) for t in toks]
        if low and low[-1] in _ADDRESS:
            last_biz = max((i for i, t in enumerate(low[:-1]) if t in _BUSINESS or t == "&"), default=-1)
            if last_biz >= 1 and low[last_biz] != "&":
                toks = toks[:last_biz + 1]          # the name ends at its last business word; the rest is address
            elif len(toks) >= 3:
                cut = len(toks) - 1
                while cut > 1 and low[cut - 1] not in _BUSINESS and low[cut] in _ADDRESS | {"the"}:
                    cut -= 1
                toks = toks[:max(cut - 1, 2)] if low[-1] in _ADDRESS and cut == len(toks) - 1 else toks[:max(cut, 2)]
        s = " ".join(toks).strip(" ,.-")
    return "" if s.lower() in _JUNK else s


SCHEMA = """
CREATE TABLE IF NOT EXISTS ch_agents (
  key TEXT PRIMARY KEY,          -- name tokens (same key as kv ch_agent:<key>)
  label TEXT NOT NULL,           -- the spelling most block companies use
  blocks INTEGER NOT NULL DEFAULT 0,
  new_blocks INTEGER NOT NULL DEFAULT 0,
  gained INTEGER NOT NULL DEFAULT 0,
  gained_names TEXT,             -- json: up to 3 [block company, from agent or null, snapshot]
  gained_on TEXT,
  latest TEXT,                   -- newest block's incorporation date (ISO)
  areas TEXT,                    -- json: top postcode areas
  state TEXT NOT NULL DEFAULT 'new',   -- new | done (looked up)
  site TEXT,
  firm_id INTEGER,
  done_at TEXT,
  refreshed_at TEXT
);
CREATE INDEX IF NOT EXISTS ch_agents_queue ON ch_agents(state, gained, new_blocks, blocks);
"""


FRESH_COLUMNS = (("fresh_blocks", "INTEGER NOT NULL DEFAULT 0"), ("fresh_names", "TEXT"),
                 ("merged_into", "TEXT"),      # ENH1: a stale old label / a name variant -> the agent's key
                 ("link_how", "TEXT"))         # BLOCKLINE: how firm_id was proved (agent_relink.is_strict_how)


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)
    # IMP6 16 Dec: block companies incorporated care of the agent in the last 14 days (new_blocks.py, weekly)
    have = {r["name"] for r in ctx.db.all("PRAGMA table_info(ch_agents)")}
    for col, decl in FRESH_COLUMNS:
        if col not in have:
            ctx.db.execute(f"ALTER TABLE ch_agents ADD COLUMN {col} {decl}")


def _col(a, k: str, default=None):
    try:
        return a[k] if k in a.keys() else default
    except (AttributeError, IndexError, KeyError):
        return default


def akey(name: str | None) -> str:
    return " ".join(name_tokens(name or ""))


def refresh(ctx, force: bool = False) -> int:
    """Recount every agent from ch_bulk (once a day, or when a bulk load has finished). -> agents counted."""
    from .ch_bulk import ensure_table as bulk_table, parse_day
    ensure_table(ctx)
    bulk_table(ctx)
    today = ctx.now().date()
    stamp = f"{today.isoformat()}|{ctx.db.kv_get('ch_bulk_snapshot') or ''}|" \
            f"{ctx.db.scalar('SELECT COUNT(*) FROM ch_bulk WHERE sic=?', (chm.RMC,), default=0)}"
    if not force and ctx.db.kv_get("ch_agents_refreshed") == stamp:
        return 0
    since_new = today - timedelta(days=NEW_DAYS)
    since_gain = (today - timedelta(days=TAKEOVER_DAYS)).isoformat()
    agg: dict[str, dict] = defaultdict(lambda: {"names": defaultdict(int), "blocks": 0, "new": 0, "gained": [],
                                                "latest": "", "areas": defaultdict(int)})
    for r in ctx.db.all("SELECT name, care_of, area, incorporated, prev_care_of, care_changed_on FROM ch_bulk "
                        "WHERE sic=? AND care_of IS NOT NULL AND care_of != ''", (chm.RMC,)):
        label = clean_label(r["care_of"])                 # IMP1: the firm's name without the address after it
        k = akey(label)
        if not k or NOT_AGENT.search(label):
            continue
        a = agg[k]
        a["names"][label] += 1
        a["blocks"] += 1
        inc = parse_day(r["incorporated"])
        if inc and inc >= since_new:
            a["new"] += 1
        if inc:
            a["latest"] = max(a["latest"], inc.isoformat())
        if r["area"]:
            a["areas"][r["area"]] += 1
        changed = (r["care_changed_on"] or "")[:10]
        if changed and changed >= since_gain and akey(r["prev_care_of"]) != k:
            a["gained"].append([r["name"], r["prev_care_of"], changed])
    now = ctx.now().isoformat()
    rows = []
    for k, a in agg.items():
        label = max(a["names"].items(), key=lambda kv: (kv[1], kv[0]))[0]
        g = sorted(a["gained"], key=lambda x: x[2], reverse=True)
        rows.append((k, label, a["blocks"], a["new"], len(g), json.dumps(g[:3]) if g else None,
                     g[0][2] if g else None, a["latest"] or None,
                     json.dumps([x for x, _ in sorted(a["areas"].items(), key=lambda kv: -kv[1])[:3]]), now))
    ctx.db.conn.execute("BEGIN")
    ctx.db.conn.executemany(
        "INSERT INTO ch_agents(key, label, blocks, new_blocks, gained, gained_names, gained_on, latest, areas, "
        "refreshed_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET label=excluded.label, "
        "blocks=excluded.blocks, new_blocks=excluded.new_blocks, gained=excluded.gained, "
        "gained_names=excluded.gained_names, gained_on=excluded.gained_on, latest=excluded.latest, "
        "areas=excluded.areas, refreshed_at=excluded.refreshed_at", rows)
    ctx.db.conn.execute("COMMIT")
    # IMP1: rows keyed by an old uncleaned label ('... LTD THOMAS HOUSE') are no longer counted: stale, never queued
    ctx.db.execute("UPDATE ch_agents SET state='stale' WHERE refreshed_at IS NOT ? AND state != 'stale'", (now,))
    # Agents already looked up (bulk rows / Companies House API) or already in firms: done, linked to the firm.
    firms = {}
    for f in ctx.db.all("SELECT id, name, status FROM firms"):
        k = akey(f["name"])
        if k and (k not in firms or f["status"] in ("verified", "contacted", "replied")):
            firms[k] = f["id"]
    # LEAD3 (R2 round 2): also by company number - the agent's own register row (same name key, not a block
    # company) whose number is a firm's (firms named from their website never match by name: 'Neil Douglas')
    from .store import norm_company_no
    by_no = {}
    for f in ctx.db.all("SELECT id, company_no, status FROM firms WHERE company_no IS NOT NULL AND company_no != ''"):
        n = norm_company_no(f["company_no"])
        if n and (n not in by_no or f["status"] in ("verified", "contacted", "replied")):
            by_no[n] = f["id"]
    own: dict[str, set] = defaultdict(set)
    for r in ctx.db.all("SELECT b.name_norm, b.company_no FROM ch_bulk b JOIN ch_agents a ON a.key=b.name_norm "
                        "WHERE b.sic != ? AND a.firm_id IS NULL", (chm.RMC,)):
        fid = by_no.get(norm_company_no(r["company_no"]) or "")
        if fid:
            own[r["name_norm"]].add(fid)
    # Lead 16 Dec (release 5): NEW links only by agent_relink's strict matcher (company number, exact name + office /
    # registered postcode). A firm with the agent's name alone is no longer linked: the agent counts as looked up
    # (no website lookup wasted on a firm we have), but nothing states its blocks to that firm.
    from .agent_relink import ensure_link_col, flag_links, strict_how_for
    ensure_link_col(ctx.db)
    upd, hows = [], []
    for r in ctx.db.all("SELECT key, state, firm_id FROM ch_agents WHERE state NOT IN ('stale', 'merged')"):
        fid = r["firm_id"]
        named = not fid and r["key"] in firms
        if not fid:
            for cand in dict.fromkeys([*([firms[r["key"]]] if named else []), *sorted(own.get(r["key"], ()))]):
                f = ctx.db.one("SELECT * FROM firms WHERE id=?", (cand,))
                how = strict_how_for(ctx.db, f, r["key"]) if f is not None else None
                if how:
                    fid = cand
                    hows.append((f"{how} (refresh)", r["key"]))
                    ctx.db.log_event("agent_relinked", fid, "ch_agents", {"key": r["key"], "how": f"{how} (refresh)"})
                    break
        if not fid and ctx.db.kv_get(f"ch_agent_retry:{r['key']}") == "open":
            continue                     # reopened for one more lookup (reopen_lost): leave it queued
        looked = r["state"] == "done" or ctx.db.kv_get(f"ch_agent:{r['key']}") or fid or named
        if looked and (r["state"] != "done" or fid != r["firm_id"]):
            upd.append((fid, r["key"]))
    if upd:
        ctx.db.conn.executemany("UPDATE ch_agents SET state='done', firm_id=?, done_at=COALESCE(done_at, "
                                "datetime('now')) WHERE key=?", upd)
    if hows:
        ctx.db.conn.executemany("UPDATE ch_agents SET link_how=? WHERE key=?", hows)
    try:                                 # once: existing links judged (kept; name-only ones never give the line)
        flag_links(ctx)
    except Exception as e:               # noqa: BLE001 - a flag pass never stops the recount
        ctx.db.log_event("source_error", source="ch_agents:flags", data={"error": type(e).__name__})
    _mark_fresh(ctx, today)
    try:                                 # ENH1: name variants of one agent add up; stale rows point to their agent
        from .agent_fold import apply as fold
        fold(ctx)
    except Exception as e:               # noqa: BLE001 - the fold is a refinement, never stops the recount
        ctx.db.log_event("source_error", source="ch_agents:fold", data={"error": type(e).__name__,
                                                                         "msg": str(e)[:200]})
    ctx.db.kv_set("ch_agents_refreshed", stamp)
    return len(rows)


def _mark_fresh(ctx, today) -> None:
    """IMP6: fresh_blocks / fresh_names from the weekly new-block scan (blocks incorporated in the last 14 days)."""
    from .new_blocks import fresh_of
    fresh = fresh_of(ctx, today)
    ctx.db.execute("UPDATE ch_agents SET fresh_blocks=0, fresh_names=NULL WHERE fresh_blocks > 0")
    for k, blocks in fresh.items():
        ctx.db.execute("UPDATE ch_agents SET fresh_blocks=?, fresh_names=? WHERE key=?",
                       (len(blocks), json.dumps(blocks[:5]), k))


def queue(ctx, n: int) -> list:
    """Agents still to look up, best first: takeovers, a block in the last 14 days (IMP6), new blocks, size."""
    ensure_table(ctx)
    return ctx.db.all("SELECT * FROM ch_agents WHERE state='new' AND (blocks >= ? OR new_blocks > 0 OR gained > 0 "
                      "OR fresh_blocks > 0) ORDER BY gained DESC, fresh_blocks DESC, new_blocks DESC, blocks DESC, key "
                      "LIMIT ?", (MIN_BLOCKS, int(n)))


def hints_of(a) -> dict:
    h = {"blocks": int(a["blocks"] or 0)}
    if a["new_blocks"]:
        h["new_blocks"] = int(a["new_blocks"])
    if a["gained"]:
        h["takeover"] = True
        h["took_over"] = [x[0] for x in json.loads(a["gained_names"] or "[]")][:3]
    if _col(a, "fresh_blocks", 0):
        h["new_block"] = [x[0] for x in json.loads(_col(a, "fresh_names") or "[]")][:3] or True
    return h


def discover(ctx, store: Store, max_new: int, workers: int = 8) -> list[int]:
    """Look up the best agents not yet looked up (website finder), before the ordinary bulk rows."""
    from . import guess
    from .ch_bulk import _agent_record
    refresh(ctx)
    reopen_lost(ctx)
    ids: list[int] = []
    rows = queue(ctx, min(max_new, PER_RUN))
    todo = []
    for a in rows:
        ctx.db.execute("UPDATE ch_agents SET state='done', done_at=datetime('now') WHERE key=?", (a["key"],))
        if store.halt or store.name_blocked(a["label"]):
            continue
        retry = ctx.db.kv_get(f"ch_agent_retry:{a['key']}") == "open"
        if retry:
            ctx.db.kv_set(f"ch_agent_retry:{a['key']}", "done")
        rec = _agent_record(ctx, store, {"care_of": a["label"], "post_town": None}, force=retry)
        if rec and rec.get("no"):            # the agent's own bulk row (if any) needs no second lookup
            ctx.db.execute("UPDATE ch_bulk SET state='done', skipped='agent looked up', done_at=datetime('now') "
                           "WHERE company_no=? AND state='new'", (rec["no"],))
        if not rec:
            continue
        if rec.get("no"):                    # LEAD3 (R2 round 2): its company is already a firm -> link it, never
            have = _firm_by_number(ctx.db, rec["no"])                    # just skip (Neil Douglas / Common Ground)
            if have:
                if not store.name_blocked(have["name"]):
                    ctx.db.execute("UPDATE ch_agents SET firm_id=? WHERE key=?", (have["id"], a["key"]))
                    ctx.db.log_event("agent_relinked", have["id"], "ch_agents",
                                     {"key": a["key"], "blocks": a["blocks"], "how": "company number (lookup)"})
                continue
        todo.append((a, rec))
    if not todo:
        return ids
    results = guess.guess_many(ctx, [(rec["name"], rec["no"], rec["postcode"]) for _, rec in todo], workers=workers)
    for (a, rec), g in zip(todo, results):
        captcha = bool((g.hints or {}).get("captcha"))
        if not g.site or guess.trades_elsewhere(g.hints) or (captcha and int(a["blocks"] or 0) < KEEP_CAPTCHA_BLOCKS) \
                or (captcha and not guess.captcha_site_ok(g.hints)):     # a bot wall / challenge page: never kept
            continue
        if captcha:                          # LEAD3: a block manager with a CAPTCHA form is still an email lead
            ctx.db.log_event("agent_site_kept_captcha", None, "ch_agents",      # (the checker picks email or none)
                             {"key": a["key"], "blocks": a["blocks"], "site": g.site})
        area = (json.loads(a["areas"] or "[]") or ["-"])[0]
        fid = store.add(name=rec["name"], website=g.site, source="ch_bulk", keyword=f"bulk:{chm.RMC} {area}",
                        segment="core", firm_type=f"managing agent ({a['blocks']} block companies care of it)",
                        area=rec["town"], postcode=rec["postcode"], company_no=rec["no"],
                        hints={**(g.hints or {}), **hints_of(a)})
        ctx.db.execute("UPDATE ch_agents SET site=?, firm_id=COALESCE(?, firm_id) WHERE key=?", (g.site, fid, a["key"]))
        if fid:
            ids.append(fid)
            if a["gained"]:
                ctx.db.log_event("lead_signal", fid, "ch_agents", {"kind": "takeover", **hints_of(a)})
    ctx.db.log_event("agents_run", source="ch_agents", data={"looked": len(todo), "new": len(ids),
                                                              "queue_left": len(queue(ctx, 10_000))})
    return ids


RETRY_MIN_BLOCKS = 5
KEEP_CAPTCHA_BLOCKS = 3      # LEAD3: an agent's site with a CAPTCHA form is kept from this many blocks (email lead)


def _firm_by_number(db, no: str | None):
    """The firm with this company number (verified / contacted first), or None."""
    from .store import norm_company_no
    n = norm_company_no(no)
    if not n:
        return None
    return db.one("SELECT id, name, status FROM firms WHERE company_no=? ORDER BY status NOT IN "
                  "('verified','contacted','replied'), id LIMIT 1", (n,))


def reopen_lost(ctx) -> int:
    """IMP1 16 Dec: agents with RETRY_MIN_BLOCKS+ blocks that were looked up before but never became a firm (the
    old lookups used the address-laden label, and the website guesser has improved since) get ONE more lookup.
    -> agents reopened."""
    rows = ctx.db.all("SELECT key FROM ch_agents WHERE state='done' AND firm_id IS NULL AND blocks >= ?",
                      (RETRY_MIN_BLOCKS,))
    n = 0
    for r in rows:
        k = f"ch_agent_retry:{r['key']}"
        if ctx.db.kv_get(k):
            continue
        ctx.db.kv_set(k, "open")
        ctx.db.execute("UPDATE ch_agents SET state='new' WHERE key=? AND state='done'", (r["key"],))
        n += 1
    if n:
        ctx.db.log_event("agents_reopened", source="ch_agents", data={"agents": n})
    return n


def boost(a) -> float:
    """Score multiplier for an agent firm: size, new blocks, a takeover in the last TAKEOVER_DAYS."""
    f = 1.0 + min(1.0, math.log10(1 + int(a["blocks"] or 0)) / 2)
    if _col(a, "fresh_blocks", 0):
        f *= 1.5                    # IMP6: a block company set up care of it in the last 14 days
    elif a["new_blocks"]:
        f *= 1.3
    if a["gained"]:
        f *= 2.0
    return round(min(MAX_BOOST, f), 3)


def boost_verified(ctx) -> int:
    """Multiply the checker's score of verified agent firms by boost() once per check (the checker sets the score
    when it verifies; a re-check sets a fresh one). A changed boost (e.g. a takeover) is applied as the ratio.
    -> firms changed."""
    ensure_table(ctx)
    from .agent_relink import flag_links, is_strict_how
    try:                                 # once, before anything reads link_how (else old proved links lose a boost)
        flag_links(ctx)
    except Exception:                    # noqa: BLE001 - unflagged links just count as hints until the next run
        pass
    n = 0
    for r in ctx.db.all("SELECT a.key, a.blocks, a.new_blocks, a.gained, a.gained_names, a.fresh_blocks, "
                        "a.fresh_names, a.link_how, f.id, f.score, f.checked_at "
                        "FROM ch_agents a JOIN firms f ON f.id=a.firm_id WHERE f.status IN ('verified','contacted') "
                        "AND f.score IS NOT NULL AND a.state NOT IN ('stale', 'merged')"):
        # lead 16 Dec: only a STRICT link raises the firm's priority; a name-only link stays a hint (x1, and a boost
        # it had from before is taken back)
        want = boost(r) if is_strict_how(r["link_how"]) else 1.0
        key = f"agent_boost:{r['id']}"
        prev = json.loads(ctx.db.kv_get(key, "") or "{}")
        if prev.get("checked_at") == r["checked_at"]:
            old = float(prev.get("factor") or 1.0)
            if abs(old - want) < 1e-6:
                continue
            factor = want / old
        else:
            factor = want
        if abs(factor - 1.0) < 1e-6 and prev.get("checked_at") == r["checked_at"]:
            continue
        ctx.db.execute("UPDATE firms SET score=ROUND(score*?, 3) WHERE id=?", (factor, r["id"]))
        ctx.db.kv_set(key, json.dumps({"checked_at": r["checked_at"], "factor": want}))
        if r["gained"] and not prev.get("takeover") and want != 1.0:
            ctx.db.log_event("lead_signal", r["id"], "ch_agents",
                             {"kind": "takeover", "took_over": [x[0] for x in json.loads(r["gained_names"] or "[]")]})
            ctx.db.kv_set(key, json.dumps({"checked_at": r["checked_at"], "factor": want, "takeover": True}))
        n += 1
    return n


def top(ctx, n: int = 5) -> list:
    ensure_table(ctx)
    return ctx.db.all("SELECT * FROM ch_agents WHERE state != 'stale' ORDER BY gained DESC, new_blocks DESC, "
                      "blocks DESC LIMIT ?", (n,))
