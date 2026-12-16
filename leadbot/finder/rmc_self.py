"""Self-managed residents' block companies (RMC / RTM) with a website of their own (BLOCK1, 16 Dec; Ray 11:34 UK:
"block directors are also good leads").

A residents' management company (SIC 98000) or right-to-manage company owns or runs one block of flats; when no
managing agent runs it, its directors order the repairs themselves. Until now the Companies House sources only used
these companies to find their 'c/o' managing agent and skipped the rest ('skip_rmc', hundreds per run).

1. Scan (Companies House advanced search, our key, free): every active SIC 98000 company and every company whose name
   says RTM, registered in London + about an hour (the same location slices as finder/companies_house.py, London by
   year of incorporation), 500 a page, at most finder.rmc_self.scan_requests_per_run requests a run (the shared
   Companies House allowance), a new round every rescan_days. Only names that say block company are kept
   (new_blocks.is_block_company, or a building / house-number name under 98000; never an agent's or a trade's name).
   Each company is recorded once (table rmc_self) with WHERE it is registered, as a class only:
     agent   - care of a managing agent (c/o line, our register file), an address line that is an agent firm, or a
               known agent's office (the postcode its other block companies are care of: new_blocks.by_postcode).
               The AGENT is the lead, never the block. A Companies House care-of goes into ch_bulk care of that agent
               (new_blocks.hand_to_agent: the existing agent path counts it and looks the agent up); the others are
               NOT counted there (the agents' 'Companies House lists N block companies with you as managing agent'
               line must stay true) - agent_leads() looks their agent up once instead (source 'rmc_agent').
     block   - registered at the block itself (a word of the block's name in its registered address).
     virtual - a formation agent's / virtual office address.
     other   - anywhere else (an accountant, a director's own address, an agent not named): 'shared' once 3+ block
               companies use the same postcode.
   No address lines and no personal data are stored: company name, number, registered postcode and the class only.
2. Lookup (bounded by finder.rmc_self.lookups_per_day and minutes_per_run): best first (RTM companies, named
   buildings, registered at the block, inner London; numbered house conversions last), the block's OWN website with
   the free finder (guess.py) and block-shaped domains ('xyzcourt.co.uk', 'xyzcourtresidents.org.uk',
   'xyzcourt-rtm.co.uk' ...): taken only with the usual proof (company number, registered postcode + its name words,
   the full name, or a current officer's postcode + every name word - never stored). A CAPTCHA site is skipped.
   A proved site -> Store.add(source 'rmc_self', segment core, firm type FIRM_TYPE); the normal checker judges it
   (area, PECR - a company is a corporate subscriber -, still alive, form) with the block rules of checker/blocks.py:
   a site naming its managing agent makes the agent the lead instead (agent_leads); contact only through the block's own
   website form or an address on its own website domain (never a free-mail address, never a residents' portal).
3. Blocks with no website of their own are not leads for this bot (post would be the only legal route: Ray's call,
   not built); the report counts them.

Switch: tunables finder.rmc_self.enabled (+ the caps below). Read-only:
    python -m leadbot.finder.rmc_self --report                 what the source holds and found
    python -m leadbot.finder.rmc_self --measure [--pages N]    N advanced-search pages spread over the slices, counted
                                                                in memory (nothing stored)
    python -m leadbot.finder.rmc_self --measure --sample N     + the block's own website looked up for N of the
                                                                self-managed ones (polite, nothing stored)
"""
from __future__ import annotations

import argparse
import collections.abc
import hashlib
import json
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from ..checker.blocks import FIRM_TYPE, SOURCE     # one source of truth with the checker's block rules
from . import agents, ch_bulk, guess, keywords, new_blocks
from . import companies_house as chm
from .store import Store

PAGE = 500
BATCH = 24                       # rows per website-finder batch
DEFAULTS = {"enabled": True, "lookups_per_day": 3000, "minutes_per_run": 4, "scan_requests_per_run": 40,
            "rescan_days": 30, "sic_81100": True}
SHARED_MIN = 3                   # block companies at one registered postcode that make it an office (agent/accountant)
INNER = ch_bulk.INNER

# words of a block company's name that are not the building's name
BLOCK_WORDS = {"management", "managements", "company", "companies", "co", "residents", "resident", "rtm", "rmc",
               "freehold", "freeholders", "freeholds", "association", "associations", "tenants", "leaseholders",
               "right", "to", "manage", "limited", "ltd", "mgmt", "mc", "services", "maintenance", "the", "and", "of",
               "no", "number", "phase", "owners", "commonhold", "property", "estate", "properties", "investments",
               "holdings", "plc", "llp", "cic", "uk", "group", "s"}
BUILDING = re.compile(r"(?i)\b(?:court|house|mansions?|lodge|apartments?|flats|wharf|quay|point|heights|towers?|"
                      r"buildings?|place|square|gardens|mews|villas?|hall|manor|yard|works|studios|reach|view|"
                      r"village|estate|park|close|crescent|terrace|grove|walk|row|green|rise|parade|lofts?|"
                      r"residences?|chambers|gate|house|cottages|lane)\b")
STREET = re.compile(r"(?i)\b(?:road|street|avenue|lane|gardens|grove|hill|square|place|terrace|crescent|close|"
                    r"drive|way|walk|park|rise|mews|row|vale|green|common|parade)\b")
NUMBERED = re.compile(r"(?i)^(?:the\s+)?(?:flats?\s+)?\d+[a-z]?(?:\s*(?:-|to|&|and|/|,)\s*\d+[a-z]?)*\b|"
                      r"^(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|"
                      r"fifty|sixty|seventy|eighty|ninety|hundred)\b")
RTM = re.compile(r"(?i)\br\.?t\.?m\b|\bright\s+to\s+manage\b")
# the law makes an RTM company's name end '... RTM Company Limited' / '... RTM Co Ltd': outside SIC 98000 only that counts
RTM_NAME = re.compile(r"(?i)\br\.?t\.?m\.?\s+(?:company|co\b|co\.|limited\b|ltd\b)|\bright\s+to\s+manage\b")
# never a residents' block company, whatever the SIC (98000 is often misused): trades, agents, landlords, investors
NOT_BLOCK = re.compile(r"(?i)\b(?:renovations?|builders?|building services|construction|contractors?|cleaning|"
                       r"lettings?|letting agents?|estate agents?|surveyors|investments?|capital|holdings?|trading|"
                       r"consult\w*|solutions|propert(?:y|ies)|homes|estates|developments?|ventures?|enterprises?|"
                       r"group|services|associates|partners)\b")


# BLOCKB 16 Dec (research R1 round 2, card N1): residents' block companies misfiled under SIC 81100 'combined
# facilities support' (6 of the first 20 London ones: 'X Road Management Company Ltd', 'X Lessees Ltd', 'X Mansions
# Ltd'). 81100 is mostly facilities-management firms - contractors that compete with us - so only a name that is
# plainly a residents' block company counts there, and those firms keep the checker's competitor drop.
FM_SIC = "81100"
FM_WORDS = re.compile(r"(?i)\b(?:facilit(?:y|ies)|f\.?m\.?|cleaning|cleaners?|security|support|contract(?:s|ors?|ing)?|"
                      r"engineering|technical|systems|hygiene|catering|logistics|supplies|maintenance|repairs?|"
                      r"workplace|office|commercial|industrial)\b")
LESSEES = re.compile(r"(?i)\b(?:lessees?|leaseholders?)\b")
SAYS_BLOCK_CO = re.compile(r"(?i)\b(?:residents?'?|freehold(?:ers?)?|management company|man(?:agement)? co\b)")
RESI_BUILDING = re.compile(r"(?i)\b(?:court|mansions?|lodge|apartments?|flats|wharf|heights|towers?|residences?|"
                           r"quay)\b")         # not 'house' / 'gardens' alone: an FM firm's office / a gardener


def block_81100(name: str) -> bool:
    """A SIC 81100 company whose name is plainly a residents' block company: it says management company / residents
    / freehold / lessees, or it is a residential building's or a numbered house's name and nothing else ('ARCHER
    MANSIONS LIMITED', 'ELM COURT MANAGEMENT LIMITED', '12 GEOFFREY ROAD LIMITED'). Never with an FM / trade /
    agent / investor word."""
    n = " ".join((name or "").split())
    if not n or NOT_BLOCK.search(n) or FM_WORDS.search(n) or new_blocks.AGENT_NAME.search(n):
        return False
    if LESSEES.search(n) or SAYS_BLOCK_CO.search(n):
        return True
    toks, _ = building_tokens(n)
    nclass = name_class(n)
    return nclass == "house" or (nclass == "building" and bool(RESI_BUILDING.search(" ".join(toks))))


# ---------------------------------------------------------------- settings
def cfg(ctx) -> dict:
    try:
        v = ctx.tunables.get("finder", SOURCE, default=None)
    except Exception:                                  # noqa: BLE001 - tests / a fresh install
        v = None
    out = dict(DEFAULTS)
    if isinstance(v, collections.abc.Mapping):         # live tunables come back as read-only mappings
        out.update({k: v[k] for k in v})
    elif v is not None:                                # a bare true / false
        out["enabled"] = v
    return out


def enabled(ctx) -> bool:
    v = cfg(ctx).get("enabled", True)
    return v is not False and str(v).lower() not in ("false", "off", "0", "no", "none")


def _int(ctx, key: str) -> int:
    try:
        return max(0, int(cfg(ctx).get(key, DEFAULTS[key])))
    except (TypeError, ValueError):
        return int(DEFAULTS[key])


SCHEMA = """
CREATE TABLE IF NOT EXISTS rmc_self (
  company_no TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT,                       -- rtm | rmc
  postcode TEXT,                   -- the company's registered-office postcode (public register)
  area TEXT,                       -- postcode area
  locality TEXT,
  office TEXT,                     -- agent | block | virtual | other | shared (where it is registered; see module doc)
  agent TEXT,                      -- the managing agent (office 'agent')
  via TEXT,                        -- how the agent was found
  name_class TEXT,                 -- building | house | plain
  incorporated TEXT,
  company_type TEXT,
  score INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done | agent (handed to the agent path)
  site TEXT,
  proof TEXT,
  result TEXT,
  firm_id INTEGER,
  round TEXT,                      -- scan round that last saw it
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  done_at TEXT
);
CREATE INDEX IF NOT EXISTS rmc_self_pick ON rmc_self(state, office, score);
CREATE INDEX IF NOT EXISTS rmc_self_postcode ON rmc_self(postcode);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)
    if not any(r["name"] == "sic" for r in ctx.db.all("PRAGMA table_info(rmc_self)")):
        ctx.db.execute("ALTER TABLE rmc_self ADD COLUMN sic TEXT")      # BLOCKB: '81100' = found under SIC 81100


# ---------------------------------------------------------------- names (no network)
def block_kind(name: str | None, sics=()) -> str | None:
    """'rtm' / 'rmc' for a residents' block company, else None. Any SIC with a name that says RTM / right to manage;
    SIC 98000 (residents property management) unless the name says agent / trade / landlord / investor - and then
    only when it still says block company ('... Freehold', '... Management Company') or is a house number; SIC 81100
    only with a plainly block-company name (block_81100)."""
    n = " ".join((name or "").split())
    if not n:
        return None
    codes = [str(s)[:5] for s in (sics or ())]
    rmc = chm.RMC in codes
    if RTM_NAME.search(n) or (rmc and RTM.search(n)):
        return "rtm"
    if not rmc:
        return "rmc" if FM_SIC in codes and block_81100(n) else None
    if NOT_BLOCK.search(n) and not (new_blocks.is_block_company(n) or NUMBERED.search(n)):
        return None
    return "rmc"


def building_tokens(name: str) -> tuple[list[str], list[str]]:
    """('ARCHER COURT (HAMPSTEAD) MANAGEMENT COMPANY LIMITED') -> (['archer', 'court'], ['hampstead'])."""
    s = (name or "").lower().replace("&", " and ")
    place = re.findall(r"\(([^)]*)\)", s)
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\br\.t\.m\.?", " rtm ", s)
    toks = [t for t in re.sub(r"[^a-z0-9 ]+", " ", s).split() if t not in BLOCK_WORDS]
    ptoks = [t for p in place for t in re.sub(r"[^a-z0-9 ]+", " ", p).split()
             if t not in BLOCK_WORDS and not t.isdigit()]
    return toks, ptoks


def name_class(name: str) -> str:
    """building ('ARCHER COURT ...'), house (a numbered house conversion: '12 GEOFFREY ROAD LIMITED') or plain."""
    toks, _ = building_tokens(name)
    if NUMBERED.search(" ".join(toks)) and not re.search(r"(?i)\b(?:court|house|mansions?|lodge|wharf|quay|point|"
                                                          r"heights|towers?|buildings?|apartments?)\b", name or ""):
        return "house"
    if BUILDING.search(" ".join(toks)):
        return "building"
    return "plain"


def block_candidates(name: str) -> list[str]:
    """The block's own domains, most likely first ('archercourt.co.uk', 'archercourt.org.uk', 'archercourt.com',
    'archercourtresidents.co.uk', 'archer-court.co.uk', 'archercourtrtm.co.uk' ...), then the finder's usual shapes.
    The site must still prove it is this company (guess.py), so a wrong guess costs a DNS look-up, nothing more."""
    toks, place = building_tokens(name)
    base = "".join(toks)
    out: list[str] = []

    def add(label: str, tlds) -> None:
        if not label or len(label.replace("-", "")) < 5 or len(label) > 63:
            return
        for tld in tlds:
            d = label + tld
            if d not in out:
                out.append(d)
    if base and not (len(toks) == 1 and toks[0] in guess.PLACES):
        add(base, (".co.uk", ".org.uk", ".com"))
        if RTM.search(name or ""):                 # live: BATTERSEA REACH RTM COMPANY LIMITED -> batterseareachrtm.com
            add(base + "rtm", (".co.uk", ".com", ".org.uk"))
        if re.match(r"(?i)\s*the\b", name or ""):     # 'THE CONIFERS ...' -> theconifers.co.uk
            add("the" + base, (".co.uk", ".org.uk"))
        add(base + "residents", (".co.uk", ".org.uk"))
        if len(toks) >= 2:
            add("-".join(toks), (".co.uk",))
        add(base + "rtm", (".co.uk",))
        add(base + "rmc", (".co.uk",))
        add(base, (".org", ".uk", ".london"))
        if place:
            add(base + "".join(place), (".co.uk", ".org.uk"))
        add(base + "london", (".co.uk",))
        add(base + "management", (".co.uk",))
        add(base + "freehold", (".co.uk",))
    for d in guess.candidates(name):
        if d not in out:
            out.append(d)
    return out[:22]


def at_block(name: str, addr: dict) -> bool:
    """A word of the block's own name (not a generic or street-type word, 4+ letters) in its registered address:
    the company is registered at the block (usually a director's flat there)."""
    toks, _ = building_tokens(name)
    words = [t for t in toks if len(t) >= 4 and not t.isdigit() and not BUILDING.fullmatch(t)
             and not STREET.fullmatch(t) and t not in guess.PLACES]
    if not words:
        return False
    text = " ".join(str(addr.get(k) or "") for k in ("premises", "address_line_1", "address_line_2")).lower()
    text = " " + " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split()) + " "
    return any(f" {w} " in text for w in words)


def score_of(kind: str, nclass: str, office: str, area: str | None) -> int:
    s = 2 if kind == "rtm" else 0
    s += {"building": 2, "plain": 0, "house": -1}.get(nclass, 0)
    s += 1 if office == "block" else -1 if office in ("virtual", "shared") else 0
    s += 1 if area in INNER else 0
    return s


# ---------------------------------------------------------------- classify one Companies House item
class Offices:
    """The register file's agent offices, read ONCE per run (ch_bulk has no postcode index, and a scan classifies
    ~20,000 companies a run): registered postcode -> the managing agents its block companies are care of. Same rule
    as new_blocks.by_postcode: 2+ block companies there, 80%+ of them care of one agent known in ch_agents."""

    def __init__(self, ctx):
        self.by_pc: dict[str, collections.Counter] = {}
        self.rmc_pcs: collections.Counter = collections.Counter()
        self.labels: dict[str, str] = {}
        if not _has_bulk(ctx):
            return
        for r in ctx.db.all("SELECT postcode, care_of FROM ch_bulk WHERE sic=? AND postcode IS NOT NULL",
                            (chm.RMC,)):
            pc = " ".join((r["postcode"] or "").upper().split())
            self.rmc_pcs[pc] += 1
            k = agents.akey(agents.clean_label(r["care_of"])) if r["care_of"] else ""
            if k:
                self.by_pc.setdefault(pc, collections.Counter())[k] += 1
        try:
            for r in ctx.db.all("SELECT key, label FROM ch_agents"):
                self.labels[r["key"]] = r["label"]
        except Exception:                              # noqa: BLE001 - no ch_agents table yet
            pass

    def agent_at(self, postcode: str | None) -> tuple[str | None, int]:
        pc = " ".join((postcode or "").upper().split())
        c = self.by_pc.get(pc)
        total = sum(c.values()) if c else 0
        if total < new_blocks.POSTCODE_MIN:
            return None, total
        key, n = c.most_common(1)[0]
        if n / total < new_blocks.POSTCODE_SHARE:
            return None, total
        return self.labels.get(key), n


def classify(ctx, it: dict, offices: Offices | None = None) -> dict | None:
    """One advanced-search item -> a record (no address lines kept), or None (not active, not ours, not a block)."""
    if (it.get("company_status") or "active") != "active":
        return None
    addr = it.get("registered_office_address") or {}
    pc = " ".join((addr.get("postal_code") or "").upper().split())
    area = ch_bulk.area_of(pc)
    if area not in guess.OUR_AREAS:
        return None
    name = " ".join((it.get("company_name") or "").split())
    kind = block_kind(name, it.get("sic_codes") or ())
    no = (it.get("company_number") or "").strip().upper()
    if not kind or not no:
        return None
    label, via = None, None
    raw = chm.care_of(addr)
    if raw:
        label, _why = new_blocks.agent_label(ctx, raw)
        via = "care_of" if label else None
    if not label and _has_bulk(ctx):
        row = ctx.db.one("SELECT care_of FROM ch_bulk WHERE company_no=? AND sic=? AND care_of IS NOT NULL "
                         "AND care_of != ''", (no, chm.RMC))
        if row:
            label, via = agents.clean_label(row["care_of"]) or None, "care_of (register file)"
    if not label:
        line = new_blocks._firm_line(addr)
        if line:
            label, _why = new_blocks.agent_label(ctx, line)
            via = "address_line" if label else None
    if not label:
        offices = offices if offices is not None else Offices(ctx)
        label, n = offices.agent_at(pc)
        via = f"agent office (postcode, {n} block companies care of it)" if label else None
    from ..virtual_offices import is_virtual_office
    if label:
        office = "agent"
    elif pc and is_virtual_office(pc):
        office = "virtual"
    elif at_block(name, addr):
        office = "block"
    else:
        office = "other"
    nclass = name_class(name)
    codes = [str(c)[:5] for c in (it.get("sic_codes") or ())]
    return {"company_no": no, "name": name, "kind": kind, "postcode": pc or None, "area": area,
            "sic": FM_SIC if FM_SIC in codes and chm.RMC not in codes else None,
            "locality": addr.get("locality") or None, "office": office, "agent": label, "via": via,
            "name_class": nclass, "incorporated": (it.get("date_of_creation") or "")[:10] or None,
            "company_type": it.get("company_type") or None, "score": score_of(kind, nclass, office, area)}


def _has_bulk(ctx) -> bool:
    try:
        return ctx.db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'") is not None
    except Exception:                                  # noqa: BLE001
        return False


# ---------------------------------------------------------------- scan (Companies House advanced search)
def slices(towns=(), sic_81100: bool = True) -> list[dict]:
    """Every query of one scan round: SIC 98000 by registered-office location (London by year of incorporation),
    names that say RTM by location, then (BLOCKB) SIC 81100 by location (London ~2,300 companies: one slice).
    -> [{'key', 'params'}]. New kinds of slice go at the END: a round in progress goes on (see _scan_state)."""
    locs = list(dict.fromkeys(chm.OUTER_LONDON + chm.POST_TOWNS + list(towns or ())))
    years = chm._years(date.today())
    out = []
    for loc in locs:
        if loc == "London":
            for y in years:
                p = {"sic_codes": chm.RMC, "location": loc}
                if y.startswith("pre"):
                    p["incorporated_to"] = f"{int(y[3:]) - 1}-12-31"
                else:
                    p["incorporated_from"], p["incorporated_to"] = f"{y}-01-01", f"{y}-12-31"
                out.append({"key": f"sic:{chm.RMC} {loc} ~{y}", "params": p})
        else:
            out.append({"key": f"sic:{chm.RMC} {loc}", "params": {"sic_codes": chm.RMC, "location": loc}})
    for loc in locs:
        out.append({"key": f"name:rtm {loc}", "params": {"company_name_includes": "rtm", "location": loc}})
    if sic_81100:
        for loc in locs:
            out.append({"key": f"sic:{FM_SIC} {loc}", "params": {"sic_codes": FM_SIC, "location": loc}})
    return out


def _slices(ctx) -> list[dict]:
    return slices(_towns(ctx), _on(ctx, "sic_81100"))


def _on(ctx, key: str) -> bool:
    v = cfg(ctx).get(key, DEFAULTS.get(key, True))
    return v is not False and str(v).lower() not in ("false", "off", "0", "no", "none")


def _towns(ctx) -> list[str]:
    try:
        return list(ctx.tunables.get("areas", "towns", default=[]) or [])
    except Exception:                                  # noqa: BLE001
        return []


def _sig(keys: list[str]) -> str:
    return hashlib.sha1(json.dumps(keys).encode()).hexdigest()[:12]


def _scan_state(ctx, sl: list[dict]) -> dict:
    keys = [s["key"] for s in sl]
    sig = _sig(keys)
    try:
        st = json.loads(ctx.db.kv_get("rmc_self_scan") or "{}")
    except ValueError:
        st = {}
    today = ctx.now().date()
    rescan = _int(ctx, "rescan_days")
    if st and st.get("sig") != sig and 0 < int(st.get("i") or 0) <= len(keys):
        # BLOCKB: slices added at the END (SIC 81100): the round in progress goes on from where it is and reads
        # the new slices after the old ones, instead of starting every slice again
        n_old = next((n for n in range(len(keys) - 1, 0, -1) if _sig(keys[:n]) == st.get("sig")), 0)
        if n_old and int(st.get("i") or 0) <= n_old:
            st = {**st, "sig": sig, "finished": None}
    if not st or st.get("sig") != sig:
        st = {"sig": sig, "round": today.isoformat(), "i": 0, "start": 0, "finished": None}
    elif st.get("finished") and st["finished"] <= (today - timedelta(days=rescan)).isoformat():
        st = {"sig": sig, "round": today.isoformat(), "i": 0, "start": 0, "finished": None}
    return st


def scan(ctx, store: Store, max_requests: int | None = None) -> dict:
    """One bounded step of the scan round. Writes table rmc_self (and ch_bulk rows care of an agent)."""
    ensure_table(ctx)
    agents.ensure_table(ctx)
    ch_bulk.ensure_table(ctx)
    sl = _slices(ctx)
    st = _scan_state(ctx, sl)
    offices = None
    stats = {"requests": 0, "companies": 0, "kept": 0, "new": 0, "agent": 0, "round": st["round"]}
    if st.get("finished"):
        stats["finished"] = st["finished"]
        return stats
    left = _int(ctx, "scan_requests_per_run") if max_requests is None else int(max_requests)
    while left > 0 and st["i"] < len(sl) and not store.halt:
        s = sl[st["i"]]
        params = {**s["params"], "company_status": "active", "size": PAGE, "start_index": st["start"]}
        data = chm._get(ctx, store, "/advanced-search/companies", params)
        left -= 1
        if data is None:                               # allowance used up / key / network: next run goes on here
            stats["stopped"] = "Companies House not available"
            break
        stats["requests"] += 1
        if data.get("_err"):                           # this query failed: skip it this round
            st["i"], st["start"] = st["i"] + 1, 0
            continue
        items = [] if data.get("_bad") else (data.get("items") or [])
        if items and offices is None:
            offices = Offices(ctx)
        for it in items:
            stats["companies"] += 1
            rec = classify(ctx, it, offices)
            if not rec:
                continue
            stats["kept"] += 1
            stats["new"] += _record(ctx, rec, st["round"])
            if rec["office"] == "agent":
                stats["agent"] += 1
        nxt = st["start"] + len(items)
        if data.get("_bad") or len(items) < PAGE or nxt >= chm.MAX_RESULTS:
            st["i"], st["start"] = st["i"] + 1, 0
        else:
            st["start"] = nxt
    if st["i"] >= len(sl):
        st["finished"] = ctx.now().date().isoformat()
        mark_shared(ctx, offices)
        stats["finished"] = st["finished"]
    stats["slice"] = f"{min(st['i'], len(sl))}/{len(sl)}"
    ctx.db.kv_set("rmc_self_scan", json.dumps(st))
    return stats


def _record(ctx, rec: dict, round_: str) -> int:
    """Insert a block company once (a later round only refreshes what the register says now). -> 1 if new."""
    cur = ctx.db.execute(
        "INSERT OR IGNORE INTO rmc_self(company_no, name, kind, postcode, area, locality, office, agent, via, name_class,"
        " incorporated, company_type, score, state, round, sic) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rec["company_no"], rec["name"], rec["kind"], rec["postcode"], rec["area"], rec["locality"], rec["office"],
         rec["agent"], rec["via"], rec["name_class"], rec["incorporated"], rec["company_type"], rec["score"],
         "agent" if rec["office"] == "agent" else "new", round_, rec.get("sic")))
    if cur.rowcount:
        if rec["office"] == "agent" and rec["via"] == "care_of":      # only what Companies House lists care of it
            new_blocks.hand_to_agent(ctx, rec["company_no"], rec["name"], rec["postcode"], rec["locality"], rec["agent"],
                                     rec["incorporated"], rec["company_type"])
        return 1
    old = ctx.db.one("SELECT state, office FROM rmc_self WHERE company_no=?", (rec["company_no"],))
    ctx.db.execute("UPDATE rmc_self SET round=?, name=?, postcode=? WHERE company_no=?",
                   (round_, rec["name"], rec["postcode"], rec["company_no"]))
    if old and old["state"] == "new" and rec["office"] == "agent":       # came to an agent since: the agent is the lead
        ctx.db.execute("UPDATE rmc_self SET office='agent', agent=?, via=?, state='agent' WHERE company_no=?",
                       (rec["agent"], rec["via"], rec["company_no"]))
        if rec["via"] == "care_of":
            new_blocks.hand_to_agent(ctx, rec["company_no"], rec["name"], rec["postcode"], rec["locality"],
                                     rec["agent"], rec["incorporated"], rec["company_type"])
    return 0


def mark_shared(ctx, offices: Offices | None = None) -> int:
    """'other' blocks at a registered postcode 3+ block companies use (ours + the register file's 98000 rows): an
    office (an agent not named, or an accountant), not the block - looked up later."""
    offices = offices if offices is not None else Offices(ctx)
    n = 0
    for r in ctx.db.all("SELECT postcode, COUNT(*) c FROM rmc_self WHERE postcode IS NOT NULL GROUP BY postcode"):
        if (r["c"] or 0) + offices.rmc_pcs.get(r["postcode"], 0) >= SHARED_MIN:
            n += ctx.db.execute("UPDATE rmc_self SET office='shared', score=score-1 WHERE postcode=? AND office='other'",
                                (r["postcode"],)).rowcount
    return n


# ---------------------------------------------------------------- lookups (the block's own website)
def _lookups_key(ctx) -> str:
    return f"rmc_self_lookups:{ctx.now().date()}"


def lookups_left(ctx) -> int:
    used = int(ctx.db.kv_get(_lookups_key(ctx), "0") or 0)
    return max(0, _int(ctx, "lookups_per_day") - used)


def queue(ctx, n: int) -> list:
    return ctx.db.all("SELECT * FROM rmc_self WHERE state='new' AND office != 'agent' ORDER BY score DESC, "
                      "company_no LIMIT ?", (int(n),))


def _done(ctx, no: str, result: str, site: str | None = None, proof: str | None = None,
          firm_id: int | None = None, state: str = "done") -> None:
    ctx.db.execute("UPDATE rmc_self SET state=?, result=?, site=?, proof=?, firm_id=?, done_at=datetime('now') "
                   "WHERE company_no=?", (state, result, site, proof, firm_id, no))


def discover(ctx, store: Store, max_new: int, budget_s: float | None = None) -> tuple[list[int], dict]:
    """Website lookups for the best waiting blocks, bounded by the daily cap, max_new firms and budget_s seconds."""
    ensure_table(ctx)
    t0 = time.monotonic()
    budget_s = 60 * _int(ctx, "minutes_per_run") if budget_s is None else budget_s
    workers = max(1, int((ctx.tunables.get("finder", "guess_workers", default=8) if ctx.tunables else 8) or 8))
    ids: list[int] = []
    stats = {"looked_up": 0, "found": 0, "added": 0, "captcha": 0, "elsewhere": 0, "known": 0}
    while len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        room = min(BATCH, lookups_left(ctx))
        if room <= 0:
            stats["cap"] = "daily lookups used"
            break
        rows = queue(ctx, room)
        if not rows:
            break
        todo = []
        for r in rows:
            if store.name_blocked(r["name"]):
                _done(ctx, r["company_no"], "name on the do-not-contact / client / chain list")
                continue
            if ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (r["company_no"],)):
                _done(ctx, r["company_no"], "already a firm we know (same company number)")
                stats["known"] += 1
                continue
            todo.append(r)
        if not todo:
            continue
        k = _lookups_key(ctx)
        ctx.db.kv_set(k, str(int(ctx.db.kv_get(k, "0") or 0) + len(todo)))
        results = guess.guess_many(ctx, [(r["name"], r["company_no"], r["postcode"]) for r in todo],
                                   workers=workers, candidates_for=block_candidates)
        for r, g in zip(todo, results):
            stats["looked_up"] += 1
            if not g.site:
                _done(ctx, r["company_no"], "no website of its own found")
                continue
            stats["found"] += 1
            if (g.hints or {}).get("captcha"):
                stats["captcha"] += 1
                _done(ctx, r["company_no"], "own website loads a CAPTCHA everywhere", g.site, g.proof)
                continue
            if guess.trades_elsewhere(g.hints):
                stats["elsewhere"] += 1
                _done(ctx, r["company_no"], "own website shows no postcode of ours", g.site, g.proof)
                continue
            kw = f"{SOURCE}:{r['area'] or '-'}"
            kw_id = keywords.ensure(ctx, kw, SOURCE, "core", r["area"])
            fid = store.add(name=r["name"], website=g.site, source=SOURCE, keyword=kw, segment="core",
                            firm_type=FIRM_TYPE, area=r["locality"], postcode=r["postcode"], company_no=r["company_no"],
                            hints={**(g.hints or {}), "rmc_kind": r["kind"], "registered": r["office"],
                                   **({"fm_sic": True} if r["sic"] == FM_SIC else {})},
                            evidence={"proof": g.proof, "how": g.reason, "block_company": r["kind"]})
            if fid:
                ids.append(fid)
                stats["added"] += 1
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
                _done(ctx, r["company_no"], "own website found: added as a firm (checker next)", g.site, g.proof, fid)
            else:
                _done(ctx, r["company_no"], "own website already known / in contact history / duplicate name",
                      g.site, g.proof)
    stats["seconds"] = round(time.monotonic() - t0, 1)
    return ids, stats


# ---------------------------------------------------------------- blocks run by an agent: the agent is the lead
COUNTED_VIA = ("care_of", "care_of (register file)")    # what Companies House itself lists care of the agent
AGENT_SOURCE = "rmc_agent"
AGENT_TYPE = "managing agent (runs a residents' block company)"
SITE_VIA = "named on the block's own website"


def mark_agent_from_site(ctx, company_no: str | None, name: str, postcode: str | None, town: str | None,
                         label: str) -> bool:
    """checker/blocks.py: the block's own site names its managing agent. Recorded here (never in ch_bulk: the agents'
    'Companies House lists N block companies with you as managing agent' line counts only what Companies House lists);
    agent_leads() looks the agent up once. -> True if recorded."""
    if not company_no or not label:
        return False
    ensure_table(ctx)
    pc = " ".join((postcode or "").upper().split()) or None
    ctx.db.execute("INSERT OR IGNORE INTO rmc_self(company_no, name, postcode, area, locality, office, state) "
                   "VALUES (?,?,?,?,?, 'agent', 'agent')", (company_no, name or "", pc, ch_bulk.area_of(pc), town))
    return bool(ctx.db.execute("UPDATE rmc_self SET office='agent', state='agent', agent=?, via=? WHERE company_no=?",
                               (label, SITE_VIA, company_no)).rowcount)


# ---- R3 round 3 card B (lead 16 Dec): the agents of agent-run blocks as firms, ONE pass per agent. Live: 4,748+
# our-area block companies care of / at an agent, 317 agents with 2+ of them, "agents added as firms: none" (agent_leads
# below goes row by row, 40 an hour, and stops at any agent name looked up before). Each agent with AGENT_MIN_BLOCKS+
# blocks here, biggest first:
#   skip   - an excluded / never-cold name (or close to one), or not a managing agent (accountant, solicitor, an LLP
#            with no property word): agent_relink's own rules;
#   known  - already a firm by STRICT proof only: its own company's number (the one register row with exactly its
#            name), or a firm with exactly its name at one of its offices' postcodes - never a name alone;
#   agent path - Companies House lists blocks care of it (a ch_agents row): the existing agent path looks it up;
#   looked - looked up before (kv ch_agent:<key>);
#   look   - its company (our register row, else one Companies House name search inside the shared allowance), then the
#            free website finder (robots, per-host gap, time box) with the usual proof (company number / the office
#            postcode its blocks are registered at) -> Store.add(source 'rmc_agent'), the normal checker decides.
# At most finder.rmc_agents_per_day lookups a day (code default below). Never counted in ch_bulk / ch_agents: the
# 'Companies House lists N ...' line stays Companies House's own count.
AGENT_MIN_BLOCKS = 2
AGENT_LOOKUPS_PER_DAY = 0       # lead 16 Dec: card B is spent (live first run 18:54: 26 lookups -> 1 firm, rejected
                                # as a registered-office service; every agent group handled) - its lookups go to the
                                # agent path's lost agents (agent_relink.PER_DAY 25 -> 51). The pass still sorts new
                                # groups (excluded / known / agent path) with no lookup; finder.rmc_agents_per_day > 0
                                # switches the lookups back on.


def _agent_cap(ctx) -> int:
    try:
        return max(0, int(ctx.tunables.get("finder", "rmc_agents_per_day", default=AGENT_LOOKUPS_PER_DAY)))
    except (TypeError, ValueError, AttributeError):
        return AGENT_LOOKUPS_PER_DAY


def agent_groups(db, min_blocks: int = AGENT_MIN_BLOCKS) -> list[dict]:
    """Agents of our-area agent-run blocks (rmc_self office 'agent'), one per agent key, biggest first:
    {key, label, blocks, offices (postcodes, most used first), waiting (rows still 'agent', not a CH care-of)}."""
    from collections import Counter
    groups: dict[str, dict] = {}
    for r in db.all("SELECT company_no, agent, via, postcode, state FROM rmc_self WHERE office='agent' "
                    "AND agent IS NOT NULL AND agent != ''"):
        label = agents.clean_label(r["agent"])
        k = agents.akey(label)
        if not k:
            continue
        g = groups.setdefault(k, {"key": k, "labels": Counter(), "blocks": 0, "pcs": Counter(), "waiting": 0})
        g["labels"][label] += 1
        g["blocks"] += 1
        if r["postcode"] and (r["via"] or "") != SITE_VIA:     # registered at the agent's address: its office
            g["pcs"][re.sub(r"\s+", "", r["postcode"].upper())] += 1
        if r["state"] == "agent" and (r["via"] or "") not in COUNTED_VIA:
            g["waiting"] += 1
    out = []
    for g in groups.values():
        if g["blocks"] < min_blocks:
            continue
        g["label"] = max(g["labels"].items(), key=lambda kv: (kv[1], kv[0]))[0]
        g["offices"] = [p for p, _ in g["pcs"].most_common(5)]
        out.append(g)
    return sorted(out, key=lambda g: (-g["blocks"], g["key"]))


def agent_plan(db, store: Store, firms, g: dict) -> dict:
    """What the pass does with one agent group (no network): {'do': skip|known|agent_path|looked|look, ...}."""
    from . import agent_relink as R
    label, key = g["label"], g["key"]
    if R._blocked(store, label):
        return {"do": "skip", "why": "excluded name"}
    why = R.not_agent(label)
    if why:
        return {"do": "skip", "why": why}
    try:
        rows = R.company_rows(db, key)
    except Exception:                  # noqa: BLE001 - no register table yet: no own row
        rows = []
    nos = {R.norm_company_no(r["company_no"]) for r in rows} - {None}
    if len(nos) == 1:
        hit = firms.companies(nos)
        if hit:
            return {"do": "known", "why": "a firm by its company number", "firm": hit[0]["id"]}
    pcs = set(g["offices"])
    named = [f for f in firms.exact(key) if R._pc(f["postcode"]) in pcs]
    if len(named) == 1:
        return {"do": "known", "why": "a firm with exactly its name at its office postcode", "firm": named[0]["id"]}
    try:
        if db.one("SELECT 1 FROM ch_agents WHERE key=?", (key,)):
            return {"do": "agent_path", "why": "Companies House lists blocks care of it: the agent path looks it up"}
    except Exception:                  # noqa: BLE001 - no ch_agents table yet
        pass
    if db.kv_get(f"ch_agent:{key}"):
        return {"do": "looked", "why": "looked up before (agent path)"}
    why = R._close_to_excluded(store, db, label)
    if why:
        return {"do": "skip", "why": why}
    row = next((r for r in rows if R._pc(r["postcode"]) in pcs), rows[0] if len(nos) == 1 else None)
    return {"do": "look", "row": row}


def _agent_rows_done(ctx, key: str, result: str, firm_id: int | None = None) -> None:
    """Every waiting row of this agent (not the Companies House care-of ones: the agent path has those) -> agent_done."""
    ph = ",".join("?" * len(COUNTED_VIA))
    for r in ctx.db.all(f"SELECT company_no, agent FROM rmc_self WHERE office='agent' AND state='agent' AND "
                        f"COALESCE(via, '') NOT IN ({ph}) AND agent IS NOT NULL", COUNTED_VIA):
        if agents.akey(agents.clean_label(r["agent"])) == key:
            _done(ctx, r["company_no"], result, state="agent_done", firm_id=firm_id)


def agent_firms(ctx, store: Store, max_new: int = 50, budget_s: float = 240.0) -> dict:
    """Card B pass (see above): agents with AGENT_MIN_BLOCKS+ agent-run blocks, once each. -> stats."""
    from . import agent_relink as R
    from .gap import agent_company
    t0 = time.monotonic()
    ch_bulk.ensure_table(ctx)
    stats = {"agents": 0, "skip": 0, "known": 0, "agent_path": 0, "looked": 0, "looked_up": 0, "added": 0}
    day_key = f"rmc_agents_lookups:{ctx.now().date()}"
    used, cap = int(ctx.db.kv_get(day_key, "0") or 0), _agent_cap(ctx)
    todo = [g for g in agent_groups(ctx.db) if g["waiting"] and not ctx.db.kv_get(f"rmc_agent:{g['key']}")]
    if not todo:
        return stats
    firms = R._Firms(ctx.db)
    ids: list[int] = []

    def handle(meta, g) -> None:
        grp, name, no, rec_pc, town, proof_pc = meta
        stats["looked_up"] += 1
        fid = None
        if g.site and not (g.hints or {}).get("captcha") and not guess.trades_elsewhere(g.hints):
            kw = f"{AGENT_SOURCE}:{ch_bulk.area_of(rec_pc) or '-'}"
            keywords.ensure(ctx, kw, AGENT_SOURCE, "core", ch_bulk.area_of(rec_pc))
            fid = store.add(name=name, website=g.site, source=AGENT_SOURCE, keyword=kw, segment="core",
                            firm_type=f"managing agent (runs {grp['blocks']} residents' block companies)",
                            area=town, postcode=rec_pc, company_no=no,
                            hints={**(g.hints or {}), "blocks": grp["blocks"],
                                   "found_by": "agent of agent-run block companies (rmc_self)"},
                            evidence={"proof": g.proof, "how": g.reason, "agent": grp["label"],
                                      "blocks": grp["blocks"], "proof_postcode": proof_pc})
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.log_event("rmc_agent_added", fid, SOURCE, {"agent": grp["label"], "blocks": grp["blocks"]})
        result = ("its managing agent added as a firm (checker next)" if fid else
                  "its managing agent: no website found / already known" if not g.site else
                  "its managing agent's site not added (CAPTCHA / elsewhere / known)")
        ctx.db.kv_set(f"rmc_agent:{grp['key']}", result[:80])
        _agent_rows_done(ctx, grp["key"], result, fid)

    pool = guess.LookupPool(ctx, max(1, int((ctx.tunables.get("finder", "guess_workers", default=8)
                                             if ctx.tunables else 8) or 8)))
    try:
        for grp in todo:
            if store.halt or time.monotonic() - t0 > budget_s:
                break
            stats["agents"] += 1
            d = agent_plan(ctx.db, store, firms, grp)
            if d["do"] != "look":
                stats[d["do"]] += 1
                ctx.db.kv_set(f"rmc_agent:{grp['key']}", f"{d['do']}: {d['why']}"[:80])
                _agent_rows_done(ctx, grp["key"], f"its managing agent: {d['why']}", d.get("firm"))
                continue
            if used >= cap or not pool.room(lambda: max_new - len(ids), handle):
                stats["waiting"] = stats.get("waiting", 0) + 1
                continue
            r = d["row"]
            co = ({"name": r["name"], "no": r["company_no"], "postcode": r["postcode"], "town": r["post_town"]}
                  if r is not None else agent_company(ctx, store, grp["label"]))
            name = co.get("name") or grp["label"]
            why = "excluded name" if R._blocked(store, name) else R._close_to_excluded(store, ctx.db, name)
            no = R.norm_company_no(co.get("no"))
            if not why and no and firms.company([no]):
                why = "a firm by its company number (Companies House search)"
            if why:
                stats["skip" if "excluded" in why else "known"] += 1
                ctx.db.kv_set(f"rmc_agent:{grp['key']}", why[:80])
                _agent_rows_done(ctx, grp["key"], f"its managing agent: {why}")
                continue
            proof_pc = R._proof_postcode(co.get("postcode"), grp["offices"])
            used += 1
            ctx.db.kv_set(day_key, str(used))
            ctx.db.kv_set(f"ch_agent:{grp['key']}", "1")         # the agent path never repeats this lookup
            ctx.db.kv_set(f"rmc_agent:{grp['key']}", "looking")   # once: a crash part-way never repeats it
            alts = [grp["label"]] if agents.akey(grp["label"]) != agents.akey(name) else []
            pool.start((name, no, proof_pc, alts), (grp, name, no, co.get("postcode"), co.get("town"), proof_pc))
        pool.drain(handle)
    finally:
        pool.close()
    return stats


def agent_firms_report(db) -> list[str]:
    """Read-only: what the card B pass does with each agent group (how many are new to us)."""
    from collections import Counter
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from . import agent_relink as R
    if not hasattr(db, "is_suppressed"):
        db = R._RO(db)
    store = Store(SimpleNamespace(db=db, tunables=R._NoTunables(), limits=R._NoTunables(),
                                  now=lambda: datetime.now(timezone.utc)))
    firms = R._Firms(db)
    groups = agent_groups(db)
    plan, done = Counter(), Counter()
    for g in groups:
        v = db.kv_get(f"rmc_agent:{g['key']}")
        if v:
            done[v.split(":")[0].split(" (")[0][:60]] += 1
            continue
        if not g["waiting"]:                       # only Companies House care-of rows: the agent path has them
            plan["agent_path"] += 1
            continue
        d = agent_plan(db, store, firms, g)
        plan[d["do"] if d["do"] != "skip" else "skip: " + d["why"].split(" (")[0]] += 1
    added = db.scalar("SELECT COUNT(*) FROM firms WHERE source=? AND firm_type LIKE 'managing agent (runs % block "
                      "companies)'", (AGENT_SOURCE,), default=0)     # not agent_leads' '(runs a ... block company)'

    lines = [f"Agents of agent-run blocks, {AGENT_MIN_BLOCKS}+ in our area: {len(groups)} "
             f"({sum(g['blocks'] for g in groups):,} blocks); new to us (a website lookup next): {plan['look']}"]
    if plan:
        lines.append("  not handled yet: " + ", ".join(f"{k} {v}" for k, v in plan.most_common()))
    if done:
        lines.append("  handled: " + ", ".join(f"{k} {v}" for k, v in done.most_common(8)))
    lines.append(f"  added as firms (source {AGENT_SOURCE}, card B): {added}")
    return lines


def agent_leads(ctx, store: Store, n: int = 40) -> dict:
    """Agents of agent-run blocks that Companies House does NOT list care of the agent (its office's postcode, an
    agent firm's name in the registered address, or named on the block's own website): each agent looked up once,
    the way the agent path does (ch_bulk._agent_record: our register table or one Companies House search, then the
    free website finder). An agent already looked up is left to the agent path."""
    from .ch_bulk import _agent_record
    rows = ctx.db.all("SELECT * FROM rmc_self WHERE state='agent' AND agent IS NOT NULL AND COALESCE(via,'') NOT IN "
                      f"({','.join('?' * len(COUNTED_VIA))}) LIMIT ?", (*COUNTED_VIA, int(n)))
    stats = {"agents_looked_up": 0, "agents_added": 0, "agents_known": 0}
    todo = []
    for r in rows:
        if store.halt:
            break
        rec = _agent_record(ctx, store, {"care_of": r["agent"], "post_town": r["locality"]})
        if not rec or (rec.get("no") and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (rec["no"],))):
            stats["agents_known"] += 1
            _done(ctx, r["company_no"], "run by a managing agent the finder already knows", state="agent_done")
            continue
        todo.append((r, rec))
    if todo:
        results = guess.guess_many(ctx, [(rec["name"], rec["no"], rec["postcode"]) for _, rec in todo])
        for (r, rec), g in zip(todo, results):
            stats["agents_looked_up"] += 1
            fid = None
            if g.site and not (g.hints or {}).get("captcha") and not guess.trades_elsewhere(g.hints):
                kw = f"{AGENT_SOURCE}:{r['area'] or '-'}"
                keywords.ensure(ctx, kw, AGENT_SOURCE, "core", r["area"])
                fid = store.add(name=rec["name"], website=g.site, source=AGENT_SOURCE, keyword=kw, segment="core",
                                firm_type=AGENT_TYPE, area=rec.get("town"), postcode=rec.get("postcode"),
                                company_no=rec.get("no"), hints={**(g.hints or {}), "runs_block": r["name"]},
                                evidence={"proof": g.proof, "how": g.reason} if g.proof else None)
            stats["agents_added"] += 1 if fid else 0
            _done(ctx, r["company_no"], "its managing agent added as a firm (checker next)" if fid else
                  "its managing agent: no website found / already known", state="agent_done", firm_id=fid)
    return stats


def run(ctx, max_new: int = 200) -> dict:
    """Job 'rmc_self' (find lane): one bounded scan step, then bounded website lookups."""
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    ensure_table(ctx)
    store = Store(ctx)
    store.consumer = "source:rmc_self"                 # B6: its Companies House units (finder/value.py)
    if ctx.settings.companies_house_key:
        try:
            out["scan"] = scan(ctx, store)
        except Exception as e:                         # a scan error never stops the lookups
            ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["lookups"] = discover(ctx, store, max_new)
    try:                                               # card B: agents with 2+ agent-run blocks, once each
        out["agent_firms"] = agent_firms(ctx, store, max_new=50, budget_s=180.0)
    except Exception as e:                             # noqa: BLE001 - never stops the run
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    try:
        out["agents"] = agent_leads(ctx, store)
    except Exception as e:                             # noqa: BLE001 - never stops the run
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    ctx.db.log_event("rmc_self_run", source=SOURCE, data=out)
    return out


# ---------------------------------------------------------------- read-only report
OFFICE_WORDS = {"agent": "care of / at a managing agent's office -> the AGENT is the lead (agent path)",
                "block": "registered at the block itself (a director's flat there)",
                "other": "registered elsewhere (an accountant, a director's own address, an agent not named)",
                "shared": "at an office 3+ block companies use (an agent or accountant not named)",
                "virtual": "at a formation agent's / virtual office"}


def report(db) -> str:
    lines = ["Self-managed residents' block companies (RMC / RTM) with their own website - source 'rmc_self'"]
    try:
        st = json.loads(db.kv_get("rmc_self_scan") or "{}")
    except Exception:                                  # noqa: BLE001
        st = {}
    lines.append(f"Scan round {st.get('round', '-')}: slice {st.get('i', 0)}"
                 + (f", finished {st['finished']}" if st.get("finished") else ", in progress"))
    try:
        tot = db.scalar("SELECT COUNT(*) FROM rmc_self", default=0)
    except Exception:                                  # noqa: BLE001 - table not there yet
        lines.append("Nothing scanned yet (job 'rmc_self')")
        return "\n".join(lines)
    lines.append(f"Block companies in our area (London + ~1 h): {tot:,}")
    for r in db.all("SELECT office, COUNT(*) n, SUM(kind='rtm') rtm FROM rmc_self GROUP BY office ORDER BY n DESC"):
        lines.append(f"  {r['n']:6,}  {OFFICE_WORDS.get(r['office'], r['office'])} (RTM {r['rtm'] or 0})")
    for r in db.all("SELECT name_class, COUNT(*) n FROM rmc_self WHERE office != 'agent' GROUP BY name_class "
                    "ORDER BY n DESC"):
        lines.append(f"  self-managed or unknown, {r['name_class']} names: {r['n']:,}")
    try:                                               # BLOCKB: the column comes with the first scan after release
        fm = db.one(f"SELECT COUNT(*) n, SUM(office != 'agent') s, SUM(site IS NOT NULL) w FROM rmc_self "
                    f"WHERE sic='{FM_SIC}'")
        lines.append(f"  found under SIC {FM_SIC} (block-company names only): {fm['n'] or 0:,}, not agent-run "
                     f"{fm['s'] or 0:,}, own website proved {fm['w'] or 0:,}")
    except Exception:                                  # noqa: BLE001
        pass
    looked = db.one("SELECT COUNT(*) n, SUM(site IS NOT NULL) s FROM rmc_self WHERE state='done' AND result IS NOT NULL "
                    "AND result NOT LIKE 'already%' AND result NOT LIKE 'name on%'")
    n, s = (looked["n"] or 0), (looked["s"] or 0)
    lines.append(f"Own-website lookups: {n:,} done, {s:,} websites proved ({s / n:.1%})" if n else
                 "Own-website lookups: none yet")
    for r in db.all("SELECT result, COUNT(*) c FROM rmc_self WHERE result IS NOT NULL GROUP BY result ORDER BY c DESC"):
        lines.append(f"  {r['c']:6,}  {r['result']}")
    for r in db.all("SELECT proof, COUNT(*) c FROM rmc_self WHERE site IS NOT NULL GROUP BY proof ORDER BY c DESC"):
        lines.append(f"  proof {r['proof']}: {r['c']}")
    waiting = db.scalar("SELECT COUNT(*) FROM rmc_self WHERE state='new' AND office != 'agent'", default=0)
    no_site = db.scalar("SELECT COUNT(*) FROM rmc_self WHERE state='done' AND site IS NULL AND office != 'agent' "
                        "AND result='no website of its own found'", default=0)
    lines.append(f"Waiting for a lookup: {waiting:,}")
    lines.append(f"No website of their own (not leads for this bot; post would be the only legal route - Ray's call, "
                 f"not built): {no_site:,} looked up, + those still waiting found the same way")
    for r in db.all("SELECT key, value FROM kv WHERE key LIKE 'rmc_self_lookups:%' ORDER BY key DESC LIMIT 3"):
        lines.append(f"Lookups {r['key'].split(':', 1)[1]}: {r['value']}")
    st2 = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
    lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st2) or "none"))
    for r in db.all("SELECT reject_reason, COUNT(*) n FROM firms WHERE source=? AND status='rejected' GROUP BY "
                    "reject_reason ORDER BY n DESC LIMIT 8", (SOURCE,)):
        lines.append(f"  rejected: {(r['reject_reason'] or '')[:100]} ({r['n']})")
    ch = db.all("SELECT channel, COUNT(*) n FROM firms WHERE source=? AND status IN ('verified','contacted','replied') "
                "GROUP BY channel", (SOURCE,))
    lines.append("Verified by channel: " + (" · ".join(f"{r['channel']} {r['n']}" for r in ch) or "none"))
    sent = db.scalar("SELECT COUNT(DISTINCT m.firm_id) FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.source=? "
                     "AND m.channel='form' AND m.status='sent'", (SOURCE,), default=0)
    lines.append(f"Forms sent to them: {sent}")
    for r in db.all("SELECT COALESCE(via,'-') via, COUNT(*) n FROM rmc_self WHERE office='agent' GROUP BY via "
                    "ORDER BY n DESC LIMIT 8"):
        lines.append(f"  agent-run blocks, agent from {r['via']}: {r['n']:,}")
    ag = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (AGENT_SOURCE,))
    lines.append("Their agents added as firms (not listed care of them at Companies House): "
                 + (" · ".join(f"{r['status']} {r['n']}" for r in ag) or "none"))
    try:                                               # card B: the agents with 2+ agent-run blocks, once each
        lines += agent_firms_report(db)
    except Exception as e:                             # noqa: BLE001 - the report never fails on this part
        lines.append(f"Agents of agent-run blocks: report part failed ({type(e).__name__})")
    return "\n".join(lines)


# ---------------------------------------------------------------- read-only measurement (nothing stored)
FM_GROUP = f"SIC {FM_SIC} (block-company names only)"


def _group(key: str) -> str:
    if key.startswith(f"sic:{FM_SIC} "):
        return FM_GROUP
    return "RTM names" if key.startswith("name:") else "SIC 98000, London by year" if " London ~" in key \
        else "SIC 98000, other towns"


def measure(ctx, get, pages: int = 12, sample: int = 0, look=None, officers=None, out=print,
            pause_s: float = 0.5) -> dict:
    """pages advanced-search pages (the first page of that many slices, spread over the three kinds of slice), counted
    in memory, then scaled to every slice of the round; sample: the block's own website looked up for that many of the
    self-managed ones (best first), polite, nothing stored. get(params) -> CH JSON; look: guess.guess-like (tests)."""
    sl = _slices(ctx)
    pages = max(1, min(int(pages), 40))
    groups: dict[str, list[dict]] = {}
    for s_ in sl:
        groups.setdefault(_group(s_["key"]), []).append(s_)
    share = {"SIC 98000, London by year": 0.35, "SIC 98000, other towns": 0.35, "RTM names": 0.15, FM_GROUP: 0.15}
    pick: list[dict] = []
    for g, rows in groups.items():
        n = max(1, round(pages * share.get(g, 0.2)))
        step = max(1, len(rows) // n)
        pick += rows[::step][:n]
    pick = pick[:max(pages, len(groups))]
    counts: dict = {"pages": 0, "companies": 0, "blocks": 0}
    per_group: dict[str, dict] = {g: {"slices": len(rows), "read": 0, "hits": 0, "page_items": 0, "blocks": 0,
                                      "self": 0} for g, rows in groups.items()}
    by_office: collections.Counter = collections.Counter()
    by_class: collections.Counter = collections.Counter()
    by_kind: collections.Counter = collections.Counter()
    self_managed: list[dict] = []
    seen: set[str] = set()
    offices = Offices(ctx)
    for s_ in pick:
        params = {**s_["params"], "company_status": "active", "size": PAGE, "start_index": 0}
        try:
            data = get(params) or {}
        except Exception as e:                         # noqa: BLE001 - say it, go on
            out(f"  {s_['key']}: {type(e).__name__}")
            continue
        counts["pages"] += 1
        pg = per_group[_group(s_["key"])]
        items = data.get("items") or []
        out(f"  {s_['key']}: {len(items)} of {data.get('hits', '?')}")
        pg["read"] += 1
        pg["page_items"] += len(items)
        try:
            pg["hits"] += int(data.get("hits") or len(items))
        except (TypeError, ValueError):
            pg["hits"] += len(items)
        for it in items:
            counts["companies"] += 1
            rec = classify(ctx, it, offices)
            if not rec:
                continue
            pg["blocks"] += 1                          # per kind of slice: what scales to the whole area
            pg["self"] += 1 if rec["office"] != "agent" else 0
            if rec["company_no"] in seen:              # an RTM company under SIC 98000 is in both kinds of slice
                continue
            seen.add(rec["company_no"])
            counts["blocks"] += 1
            by_office[rec["office"]] += 1
            by_kind[rec["kind"]] += 1
            if rec["office"] != "agent":
                by_class[rec["name_class"]] += 1
                self_managed.append(rec)
        if pause_s:
            time.sleep(pause_s)
    pcs = collections.Counter(r["postcode"] for r in self_managed if r["postcode"])
    for r in self_managed:                             # shared offices inside the sample
        if r["office"] == "other" and pcs[r["postcode"]] >= SHARED_MIN:
            r["office"] = "shared"
            by_office["other"] -= 1
            by_office["shared"] += 1
    out(f"{counts['companies']} companies read ({counts['pages']} pages), {counts['blocks']} block companies in our area")
    for k, v in by_office.most_common():
        out(f"  {v:5}  {OFFICE_WORDS.get(k, k)}")
    out("  kinds: " + ", ".join(f"{k} {v}" for k, v in by_kind.most_common()))
    out("  self-managed / unknown by name: " + ", ".join(f"{k} {v}" for k, v in by_class.most_common()))
    est = {"blocks": 0.0, "self": 0.0}
    est_fm = {"blocks": 0.0, "self": 0.0}
    out("Whole area, scaled from the slices read (RTM names overlap SIC 98000):")
    for g, pg in per_group.items():
        if not pg["read"] or not pg["page_items"]:
            out(f"  {g}: {pg['slices']} slices, none read")
            continue
        companies = pg["hits"] / pg["read"] * pg["slices"]
        blocks = companies * pg["blocks"] / pg["page_items"]
        selfm = companies * pg["self"] / pg["page_items"]
        out(f"  {g}: {pg['slices']} slices, ~{companies:,.0f} companies, ~{blocks:,.0f} block companies in our "
            f"area, ~{selfm:,.0f} not care of / at a managing agent")
        if g == FM_GROUP:
            est_fm["blocks"] += blocks
            est_fm["self"] += selfm
        elif g != "RTM names":
            est["blocks"] += blocks
            est["self"] += selfm
    out(f"  SIC 98000 total: ~{est['blocks']:,.0f} block companies in our area, ~{est['self']:,.0f} self-managed or "
        "not known to be agent-run")
    if FM_GROUP in per_group:
        out(f"  SIC {FM_SIC} total (new): ~{est_fm['blocks']:,.0f} block companies in our area, ~{est_fm['self']:,.0f} "
            "self-managed or not known to be agent-run (some may also be filed under 98000)")
    res = {**counts, "office": dict(by_office), "class": dict(by_class), "kind": dict(by_kind),
           "estimate": {k: round(v) for k, v in est.items()},
           "estimate_81100": {k: round(v) for k, v in est_fm.items()}, "groups": per_group}
    if sample and self_managed:
        ranked = sorted(self_managed, key=lambda r: (-r["score"], r["company_no"]))
        step = max(1, len(ranked) // sample)            # spread over the whole queue order: a fair hit rate
        res["sample"] = _sample(ctx, ranked[::step][:sample], look=look, officers=officers, out=out)
        if res["sample"]["looked"] and est["self"]:
            rate = res["sample"]["found"] / res["sample"]["looked"]
            out(f"  -> at that rate: ~{est['self'] * rate:,.0f} of the ~{est['self']:,.0f} have a website of their own "
                f"we can prove; the rest are reachable only by post")
    return res


def _sample(ctx, rows: list[dict], look=None, officers=None, out=print) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    from ..http import USER_AGENT
    from .guess_sample import why

    def one(r):
        tr: list = []
        kw = {"candidates_for": block_candidates, "trace": tr}
        if officers is not None:
            kw["officer_postcodes"] = lambda no=r["company_no"]: officers(no)
        try:
            g = (look or guess.guess)(ctx.fetcher.client, USER_AGENT, r["name"], r["company_no"], r["postcode"], **kw)
        except Exception as e:                         # noqa: BLE001
            g = guess.Guess(None, 0, 0.0, f"error ({type(e).__name__})")
        return r, g, tr
    with ThreadPoolExecutor(max_workers=8) as pool:
        res = list(pool.map(one, rows))
    hits = [(r, g) for r, g, _ in res if g.site]
    out(f"Own website looked up for {len(rows)} self-managed block companies (best first, read-only): "
        f"{len(hits)} proved ({len(hits) / len(rows):.0%})")
    reasons = collections.Counter(why(tr, g) for _, g, tr in res)
    for k, v in reasons.most_common():
        out(f"    {v:3}  {k}")
    for r, g in hits:
        out(f"  {r['name'][:50]:50} {g.site} ({g.proof}){' CAPTCHA' if (g.hints or {}).get('captcha') else ''}")
    looked_by = collections.Counter(r["name_class"] for r in rows)
    found_by = collections.Counter(r["name_class"] for r, _ in hits)
    out("  by name: " + ", ".join(f"{k} {found_by.get(k, 0)}/{v}" for k, v in looked_by.most_common()))
    return {"looked": len(rows), "found": len(hits), "captcha": sum(1 for _, g in hits if (g.hints or {}).get("captcha")),
            "found_by_class": dict(found_by), "looked_by_class": dict(looked_by)}


def _ro_ctx(db, client, key: str):
    """A read-only context for --measure: the bot's database read-only, its towns from the live tunables copy."""
    from types import SimpleNamespace
    towns: list = []
    try:
        row = db.one("SELECT value FROM tunables WHERE key='all'")
        towns = list(((json.loads(row["value"]) if row else {}).get("areas") or {}).get("towns") or [])
    except Exception:                                  # noqa: BLE001
        towns = []

    class _T:
        def get(self, *keys, default=None):
            return towns if keys == ("areas", "towns") else default
    return SimpleNamespace(db=db, tunables=_T(), fetcher=SimpleNamespace(client=client),
                           settings=SimpleNamespace(companies_house_key=key))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.rmc_self",
                                 description="Read-only: self-managed residents' block companies source.")
    ap.add_argument("--report", action="store_true", help="what the source holds and found (default)")
    ap.add_argument("--measure", action="store_true", help="read --pages search pages and count (nothing stored)")
    ap.add_argument("--pages", type=int, default=12)
    ap.add_argument("--sample", type=int, default=0, help="with --measure: own-website lookups for N blocks")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    if not a.measure:
        print(report(db))
        return 0
    if not st.companies_house_key:
        print("no Companies House key")
        return 1
    import httpx
    from ..http import USER_AGENT
    client = httpx.Client(timeout=30.0, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"})
    ctx = _ro_ctx(db, client, st.companies_house_key)

    def get(params):
        r = client.get(chm.API + "/advanced-search/companies", params=params, auth=(st.companies_house_key, ""))
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        return r.json()

    def officers(no: str) -> set:
        r = client.get(f"{chm.API}/company/{no}/officers", params={"items_per_page": 50},
                       auth=(st.companies_house_key, ""))
        if r.status_code != 200:
            return set()
        return {((i.get("address") or {}).get("postal_code") or "").upper().strip()
                for i in r.json().get("items", []) or [] if not i.get("resigned_on")} - {""}
    print(f"Self-managed block companies - measure (read-only, nothing stored), {date.today()}")
    measure(ctx, get, a.pages, max(0, min(a.sample, 60)), officers=officers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
