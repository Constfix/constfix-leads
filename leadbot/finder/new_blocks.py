"""New residents' block companies, weekly (IMP6, 16 Dec; Ray 03:44 'more block managers').

A residents' management / right-to-manage / freehold company set up in the last two weeks has a managing agent that
has just taken the block on, and that agent needs contractors for it: a fresh reason to contact the agent.

Weekly (job new_blocks), with our Companies House key, free:
1. Companies House advanced search for companies incorporated in the last LOOKBACK_DAYS: SIC 98000 (residents'
   property management), plus names that say block company ('... RTM Company', '... Management Company',
   '... Freehold', 'Residents', '... Court/House ... Management') whatever their SIC. Our postcode areas only.
2. The managing agent, from the block company's registered office:
   - the care-of line ('C/O ACME BLOCK MANAGEMENT LTD'): the search result, else the company profile (one call
     per block company, at most MAX_PROFILES a run, DELAY seconds apart: far under Companies House's 600 per 5 min);
   - else an address line that is itself a firm's name ('Acme Estates Ltd, 12 High St');
   - else the same registered-office postcode as other block companies that are all care of one agent.
   Cleaned with agents.clean_label (IMP1). People, accountants, formation / registered-office services and other
   block companies are never taken as the agent.
3. Recorded (table new_blocks: block company, number, date, agent, how attributed; never deleted) and put into
   ch_bulk care of the agent, so agents.refresh counts it: the agent's fresh_blocks (last FRESH_DAYS) puts it at
   the front of the agent queue (after takeovers), Store.add carries 'new_block' as a hint (found priority +0.1),
   and a verified agent's score gets x1.5 instead of x1.3 (agents.boost). An agent looked up before without a
   website gets one more look-up (at most once a month). A linked firm gets a 'lead_signal' event (new_block).

Company names and numbers only; no personal data (a care-of line that looks like a person is skipped, not stored).
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import date, timedelta

import httpx

from . import agents, ch_bulk, guess
from . import companies_house as chm

LOOKBACK_DAYS = 14
FRESH_DAYS = 14
PAGE = 500
MAX_PAGES = 4                # per query
MAX_PROFILES = 150           # company profile look-ups per run
DELAY = 0.6                  # seconds between Companies House calls (limit is 600 per 5 minutes)
NAME_QUERIES = ("rtm", "management company", "freehold", "residents")
REOPEN_DAYS = 30
POSTCODE_MIN = 2             # postcode attribution: at least this many block companies there ...
POSTCODE_SHARE = 0.8         # ... and this share of them care of the same agent

BLOCK_NAME = re.compile(
    r"(?i)\b(?:r\.?t\.?m\.?|right to manage|residents?'?|tenants'? association|freehold(?:ers?)?|"
    r"(?:management|maintenance) company|man(?:agement)? co\b|"
    r"(?:court|house|mansions|lodge|apartments?|flats|gardens|place|wharf|quay|point|heights|terrace|row)\b"
    r"[\w\s&'\-]{0,30}?\bmanagement)\b")
AGENT_NAME = re.compile(r"(?i)\b(?:block|estate|property|leasehold|residential)\s+manag|\bmanaging agents?\b|"
                        r"\blettings?\b|\bsurveyors\b|\bestates\b")
PERSON_TITLE = re.compile(r"(?i)^(?:mr|mrs|ms|miss|dr|sir|prof|professor|lady|lord|rev)\b\.?\s")
NOT_AGENT = re.compile(r"(?i)\b(?:accountan\w*|accounting|bookkeep\w*|solicitors?|secretar\w*|audit\w*|\w*tax\b|"
                       r"formations?|chartered|registered office|virtual office|company services|"
                       r"business (?:centre|services)|mail ?box(?:es)?|incorporations?)\b")
_LEGAL = {"ltd", "limited", "llp", "plc", "company", "co", "cic", "group", "partners", "associates"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS new_blocks (
  company_no TEXT PRIMARY KEY,
  name TEXT NOT NULL,              -- the block company
  incorporated TEXT,               -- ISO date
  postcode TEXT,
  area TEXT,
  agent_key TEXT,                  -- agents.akey of the managing agent (NULL: not attributed)
  agent_label TEXT,
  via TEXT,                        -- care_of | care_of_profile | address_line | postcode (N blocks) | why skipped
  found_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS new_blocks_agent ON new_blocks(agent_key, incorporated);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def is_block_company(name: str | None, sics: list[str] | None = None) -> bool:
    """SIC 98000, or a name that says residents' block company (not a managing agent's own name)."""
    if chm.RMC in [str(s)[:5] for s in (sics or [])]:
        return True
    n = name or ""
    return bool(BLOCK_NAME.search(n)) and not (AGENT_NAME.search(n) and not re.search(r"(?i)\brtm\b|freehold", n))


def _firm_line(addr: dict) -> str | None:
    """An address line that is a firm's name itself: 'Acme Estates Ltd, 12 High St' -> 'Acme Estates Ltd'."""
    for field in ("premises", "address_line_1", "address_line_2"):
        v = (addr.get(field) or "").strip()
        if not v:
            continue
        head = re.split(r",|\s+\d", v)[0].strip(" .-")
        toks = set(re.sub(r"[^a-z& ]", " ", head.lower()).split())
        if len(head) >= 4 and (toks & {"ltd", "limited", "llp", "plc"} or toks & agents._BUSINESS):
            return head
    return None


def _known(ctx, key: str) -> bool:
    r = ctx.db.one("SELECT blocks, firm_id FROM ch_agents WHERE key=?", (key,))
    return bool(r) and ((r["blocks"] or 0) >= 2 or bool(r["firm_id"]))


def looks_like_person(label: str) -> bool:
    if PERSON_TITLE.match(label):
        return True
    toks = re.sub(r"[^a-z& ]", " ", label.lower()).split()
    return 2 <= len(toks) <= 4 and not (set(toks) & (_LEGAL | agents._BUSINESS)) and "&" not in toks


def agent_label(ctx, raw: str | None) -> tuple[str | None, str | None]:
    """(cleaned agent name, None) or (None, why it isn't an agent)."""
    label = agents.clean_label(raw)
    if not label:
        return None, "no name"
    if NOT_AGENT.search(label) or agents.NOT_AGENT.search(label):
        return None, "accountant / formation or office service"
    if BLOCK_NAME.search(label) and not AGENT_NAME.search(label):
        return None, "another block company"
    if not guess.relevance(label, guess.MGMT_CODES[1])[0]:
        return None, "not an agent's name"
    if looks_like_person(label) and not _known(ctx, agents.akey(label)):
        return None, "looks like a person"
    return label, None


def by_postcode(ctx, postcode: str | None, exclude: str | None = None) -> tuple[str | None, int]:
    """The one agent that the other block companies at this registered-office postcode are care of."""
    pc = " ".join((postcode or "").upper().split())
    if not pc:
        return None, 0
    labels = Counter()
    for r in ctx.db.all("SELECT care_of FROM ch_bulk WHERE sic=? AND postcode=? AND care_of IS NOT NULL "
                        "AND care_of != '' AND company_no != ?", (chm.RMC, pc, exclude or "")):
        lab = agents.clean_label(r["care_of"])
        if agents.akey(lab):
            labels[agents.akey(lab)] += 1
    total = sum(labels.values())
    if total < POSTCODE_MIN:
        return None, total
    key, n = labels.most_common(1)[0]
    if n / total < POSTCODE_SHARE:
        return None, total
    row = ctx.db.one("SELECT label FROM ch_agents WHERE key=?", (key,))
    return (row["label"] if row else None), n


def attribute(ctx, item: dict, profile_budget: list[int]) -> tuple[str | None, str]:
    """(agent label, via) or (None, why not)."""
    addr = item.get("registered_office_address") or {}
    raw, via = chm.care_of(addr), "care_of"
    if not raw and not addr.get("care_of") and profile_budget[0] > 0:
        profile_budget[0] -= 1
        prof = _get(ctx, f"/company/{item.get('company_number')}")
        if prof is None:
            return None, "profile not fetched"
        addr = (prof or {}).get("registered_office_address") or addr
        raw, via = chm.care_of(addr), "care_of_profile"
    if raw:
        label, why = agent_label(ctx, raw)
        if label:
            return label, via
        if why in ("looks like a person", "accountant / formation or office service"):
            return None, why
    line = _firm_line(addr)
    if line:
        label, why = agent_label(ctx, line)
        if label:
            return label, "address_line"
    label, n = by_postcode(ctx, addr.get("postal_code"), item.get("company_number"))
    if label:
        return label, f"postcode ({n} block companies care of it)"
    return None, "no agent named"


class _Stop(Exception):
    pass


def _get(ctx, path: str, params: dict | None = None) -> dict | None:
    """Companies House GET, paced. {} = not found; None = error (logged); raises _Stop on 401/429/5xx."""
    if DELAY:
        time.sleep(DELAY)
    try:
        r = ctx.fetcher.client.get(chm.API + path, params=params, auth=(ctx.settings.companies_house_key, ""),
                                   timeout=httpx.Timeout(30.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="new_blocks", data={"error": type(e).__name__})
        return None
    if r.status_code == 404:
        return {}
    if r.status_code in (401, 403, 429) or r.status_code >= 500:
        ctx.db.log_event("source_error", source="new_blocks", data={"status": r.status_code, "path": path[:60]})
        raise _Stop(r.status_code)
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="new_blocks", data={"status": r.status_code, "path": path[:60]})
        return None
    return r.json()


def candidates(ctx, today: date, days: int) -> list[dict]:
    """Block companies incorporated in the window, in our postcode areas, deduplicated by number."""
    base = {"incorporated_from": (today - timedelta(days=days)).isoformat(), "incorporated_to": today.isoformat(),
            "company_status": "active", "size": PAGE}
    queries = [{"sic_codes": chm.RMC}] + [{"company_name_includes": q} for q in NAME_QUERIES]
    seen: dict[str, dict] = {}
    for q in queries:
        start = 0
        for _ in range(MAX_PAGES):
            d = _get(ctx, "/advanced-search/companies", {**base, **q, "start_index": start})
            items = (d or {}).get("items") or []
            for it in items:
                no = it.get("company_number")
                pc = (it.get("registered_office_address") or {}).get("postal_code")
                if not no or no in seen or ch_bulk.area_of(pc) not in ch_bulk.POSTCODE_AREAS:
                    continue
                if is_block_company(it.get("company_name"), it.get("sic_codes")):
                    seen[no] = it
            if len(items) < PAGE:
                break
            start += len(items)
    return list(seen.values())


def run(ctx, days: int = LOOKBACK_DAYS) -> dict:
    out = {"seen": 0, "new": 0, "attributed": 0, "agents": 0, "profiles": 0, "skipped": {}, "stopped": None}
    if ctx.paused or not ctx.settings.companies_house_key:
        return out
    ensure_table(ctx)
    agents.ensure_table(ctx)
    ch_bulk.ensure_table(ctx)
    today = ctx.now().date()
    budget = [MAX_PROFILES]
    touched: dict[str, list[dict]] = {}
    try:
        cands = candidates(ctx, today, days)
        out["seen"] = len(cands)
        for it in cands:
            no = it["company_number"]
            if ctx.db.one("SELECT 1 FROM new_blocks WHERE company_no=?", (no,)):
                continue
            out["new"] += 1
            label, via = attribute(ctx, it, budget)
            addr = it.get("registered_office_address") or {}
            pc = " ".join((addr.get("postal_code") or "").upper().split())
            inc = (it.get("date_of_creation") or "")[:10]
            key = agents.akey(label) if label else None
            ctx.db.execute("INSERT OR IGNORE INTO new_blocks(company_no, name, incorporated, postcode, area, agent_key, "
                           "agent_label, via) VALUES (?,?,?,?,?,?,?,?)",
                           (no, it.get("company_name") or "", inc, pc, ch_bulk.area_of(pc), key, label, via))
            if not label:
                out["skipped"][via] = out["skipped"].get(via, 0) + 1
                continue
            out["attributed"] += 1
            cur = ctx.db.execute(
                "INSERT OR IGNORE INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
                "care_of, category, incorporated, score, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (no, it.get("company_name") or "", agents.akey(it.get("company_name")), chm.RMC, "core", pc,
                 ch_bulk.area_of(pc), addr.get("locality") or "", label, it.get("company_type") or "", inc, 3 + 3))
            if not cur.rowcount:
                ctx.db.execute("UPDATE ch_bulk SET care_of=? WHERE company_no=? AND (care_of IS NULL OR care_of='')",
                               (label, no))
            touched.setdefault(key, []).append({"block": it.get("company_name"), "no": no, "incorporated": inc,
                                                "via": via})
    except _Stop as e:
        out["stopped"] = f"Companies House {e.args[0]}"
    out["profiles"] = MAX_PROFILES - budget[0]
    out["agents"] = len(touched)
    if touched:
        agents.refresh(ctx, force=True)
        for key, blocks in touched.items():
            _follow_up(ctx, key, blocks, today)
    ctx.db.kv_set("new_blocks_last", json.dumps({"at": ctx.now().isoformat(), **out}))
    ctx.db.log_event("new_blocks", source="new_blocks", data=out)
    return out


def _follow_up(ctx, key: str, blocks: list[dict], today: date) -> None:
    """The agent behind a new block: a linked firm gets a lead_signal; an agent looked up before without a website
    gets one more look-up (at most once per REOPEN_DAYS)."""
    a = ctx.db.one("SELECT key, state, firm_id FROM ch_agents WHERE key=?", (key,))
    if not a:
        return
    if a["firm_id"]:
        ctx.db.log_event("lead_signal", a["firm_id"], "new_blocks", {"kind": "new_block", "blocks": blocks[:5]})
        return
    if a["state"] == "done":
        k = f"ch_agent_fresh:{key}"
        last = ctx.db.kv_get(k)
        if last and last >= (today - timedelta(days=REOPEN_DAYS)).isoformat():
            return
        ctx.db.kv_set(k, today.isoformat())
        ctx.db.kv_set(f"ch_agent_retry:{key}", "open")
        ctx.db.execute("UPDATE ch_agents SET state='new' WHERE key=? AND state='done'", (key,))


def hand_to_agent(ctx, no: str, name: str, postcode: str | None, town: str | None, label: str | None,
                  incorporated: str | None = None, ctype: str | None = None) -> bool:
    """BLOCK1 16 Dec: a block company that Companies House lists care of a managing agent (finder/rmc_self.py scan)
    goes into ch_bulk care of that agent, the same row run() writes, so the existing agent path counts it
    (agents.refresh) and looks the agent up. Only for a real Companies House care-of: the count feeds the agents'
    'Companies House lists N ...' line. -> True if the register table changed."""
    if not label or not no:
        return False
    try:
        ch_bulk.ensure_table(ctx)
        pc = " ".join((postcode or "").upper().split()) or None
        # an agent already looked up needs no second look: the row is counted (agents.refresh reads every state) but
        # not left waiting - thousands of waiting rows would read as 'register file not used up' (gap.py, load_urgent)
        seen = bool(ctx.db.kv_get(f"ch_agent:{agents.akey(agents.clean_label(label))}"))
        cur = ctx.db.execute(
            "INSERT OR IGNORE INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, "
            "care_of, category, incorporated, score, snapshot, state, skipped, done_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,CASE WHEN ?='done' THEN datetime('now') END)",
            (no, name or "", agents.akey(name), chm.RMC, "core", pc, ch_bulk.area_of(pc), town or "", label,
             ctype or "", incorporated or "", 3, "done" if seen else "new", "agent seen" if seen else None,
             "done" if seen else "new"))
        if cur.rowcount:
            return True
        return bool(ctx.db.execute("UPDATE ch_bulk SET care_of=? WHERE company_no=? AND (care_of IS NULL OR care_of='')",
                                   (label, no)).rowcount)
    except Exception as e:                             # noqa: BLE001 - the hand-off is extra, never stops a run
        ctx.db.log_event("source_error", source="new_blocks", data={"error": type(e).__name__, "msg": str(e)[:200]})
        return False


def fresh_of(ctx, today: date) -> dict[str, list[list]]:
    """agent key -> [[block company, number, incorporated], ...] for blocks incorporated in the last FRESH_DAYS."""
    try:
        rows = ctx.db.all("SELECT agent_key, name, company_no, incorporated FROM new_blocks WHERE agent_key IS NOT NULL "
                          "AND incorporated >= ? ORDER BY incorporated DESC",
                          ((today - timedelta(days=FRESH_DAYS)).isoformat(),))
    except Exception:           # table not there yet (no weekly run so far)
        return {}
    out: dict[str, list[list]] = {}
    for r in rows:
        out.setdefault(r["agent_key"], []).append([r["name"], r["company_no"], r["incorporated"]])
    return out


def report(ctx) -> str:
    """Read-only: the last run and the new blocks per agent (python -m leadbot.finder.new_blocks --report)."""
    ensure_table(ctx)
    last = json.loads(ctx.db.kv_get("new_blocks_last") or "{}")
    lines = [f"last run: {last.get('at', 'never')}  seen {last.get('seen', 0)}, new {last.get('new', 0)}, "
             f"attributed {last.get('attributed', 0)} to {last.get('agents', 0)} agents, "
             f"profiles {last.get('profiles', 0)}, skipped {last.get('skipped', {})}"
             + (f", stopped: {last['stopped']}" if last.get("stopped") else "")]
    tot = ctx.db.one("SELECT COUNT(*) n, SUM(agent_key IS NOT NULL) a FROM new_blocks")
    lines.append(f"all time: {tot['n'] or 0} block companies, {tot['a'] or 0} with a managing agent")
    for r in ctx.db.all("SELECT n.agent_label, COUNT(*) c, MAX(n.incorporated) latest, a.state, a.firm_id, "
                        "f.status FROM new_blocks n LEFT JOIN ch_agents a ON a.key=n.agent_key "
                        "LEFT JOIN firms f ON f.id=a.firm_id WHERE n.agent_key IS NOT NULL "
                        "GROUP BY n.agent_key ORDER BY latest DESC LIMIT 20"):
        where = f"firm {r['firm_id']} ({r['status']})" if r["firm_id"] else f"agent {r['state'] or '-'}"
        lines.append(f"  {r['c']:>2} new, latest {r['latest']}  {(r['agent_label'] or '')[:48]}  -> {where}")
    return "\n".join(lines)


def main(argv: list[str] | None = None, ctx=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="New residents' block companies -> their managing agents (weekly)")
    ap.add_argument("--report", action="store_true", help="read-only: last run and new blocks per agent (default)")
    ap.add_argument("--run", action="store_true", help="run the weekly scan now (writes; not on the diag allowlist)")
    a = ap.parse_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    if a.run and not a.report:
        print(json.dumps(run(ctx)))
        return 0
    print(report(ctx))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
