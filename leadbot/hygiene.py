"""Data hygiene: one lead per company, never a client's or chain's group brand.

Runs nightly (run_nightly). It only ever changes a firm's status (and remembers the old one so it can be undone);
it never deletes a row.

1. Duplicates. Firms are linked when they share a company number, a registrable domain (also the domain their
   site redirects to: form_url / fact_url / a capped homepage fetch), a published phone number, a contact email on
   another firm's domain, a Companies House corporate owner (PSC) that is itself one of our firms, or the same name
   (with the same postcode, unless the name is clearly distinctive). Each linked group keeps ONE firm; the others
   become status 'dup' (pointer in kv 'dup_of:<id>' and a 'dup' event). The send gate only sends to
   'verified' / 'contacted' firms, so a 'dup' is never contacted.
2. Group-owned brands. For firms with a company number, the corporate persons-with-significant-control and
   corporate officers are read from the free Companies House API (cached, capped per night). If the owner is a
   chain / client / excluded name, or a firm we must not contact, the firm becomes 'excluded' and its domain is
   suppressed.
3. Consistency. Every form/email that reached a 'dup' firm is mirrored into contact_history under the kept firm's
   domain, so the kept firm's 2-week rotation clock and 30-day rules see it (and a reply to the dup counts as a
   reply to the group).
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import httpx

from .checker import rules
from .db import norm_domain
from .finder.store import CHAIN_NAMES, registrable

API = "https://api.company-information.service.gov.uk"
# Statuses a firm can hold that may still lead to a send; only these are ever turned into 'dup'.
ACTIVE = ("found", "verified", "contacted")
# Human outcomes: they anchor a group (the rest of the group must follow them) and are never changed.
LOCKED = ("dnc", "approved", "replied", "excluded")
# One registrable domain hosts many unrelated firms here, so it can't link them.
SHARED_HOSTS = {"wixsite", "squarespace", "godaddysites", "weebly", "blogspot", "wordpress", "webflow", "netlify",
                "github", "herokuapp", "business", "site", "jimdosite", "webnode", "yolasite", "strikingly", "carrd",
                "google", "facebook", "linkedin", "instagram", "rightmove", "zoopla", "onthemarket"}
LEGALISH = rules.LEGAL_WORDS | rules.GENERIC_WORDS | {"limited", "llp", "plc", "ltd", "the"}
MAX_PHONE_SHARE = 4            # a number on more firms than this is a switchboard / virtual office / directory
DEFAULT_PSC_PER_NIGHT = 150    # companies looked up (PSC + officers = up to 2 requests each)
DEFAULT_REDIRECTS_PER_NIGHT = 150
PSC_CACHE_DAYS = 90
SCHEMA = """
CREATE INDEX IF NOT EXISTS firms_company_no ON firms(company_no);
CREATE INDEX IF NOT EXISTS ch_source ON contact_history(source);
"""


# ------------------------------------------------------------------ small helpers
def _ensure(db) -> None:
    db.executescript(SCHEMA)


def norm_company_no(no: str | None) -> str | None:
    s = re.sub(r"\s+", "", (no or "").upper())
    if not s:
        return None
    return s.zfill(8) if s.isdigit() else s


def norm_postcode(pc: str | None) -> str | None:
    s = re.sub(r"\s+", "", (pc or "").upper())
    return s or None


def norm_phone(p: str | None) -> str | None:
    d = re.sub(r"\D", "", str(p or ""))
    if d.startswith("0") and len(d) >= 10:
        d = "44" + d[1:]
    return d if len(d) >= 11 else None


def site_key(domain: str | None) -> str | None:
    """Registrable domain used to link firms; None for shared hosts (one domain, many unrelated sites)."""
    d = norm_domain(domain)
    if not d or "." not in d:
        return None
    reg = registrable(d)
    if reg.split(".")[0] in SHARED_HOSTS:
        return d                   # the full subdomain is the site there
    return reg


def _area_words(ctx) -> set[str]:
    areas = ctx.tunables.get("areas", default={}) or {}
    words: set[str] = {"london"}
    for k in ("towns", "boroughs"):
        for a in areas.get(k) or []:
            words |= set(rules.norm_name(a).split())
    return words


def name_key(name: str | None) -> str:
    return rules.norm_name(name)


def distinctive(name: str | None, area_words: set[str]) -> list[str]:
    return [t for t in name_key(name).split() if t not in LEGALISH and t not in area_words and len(t) > 1]


class _UF:
    def __init__(self):
        self.p: dict[int, int] = {}

    def find(self, x: int) -> int:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


# ------------------------------------------------------------------ redirects (capped)
def resolve_redirects(ctx, limit: int | None = None) -> int:
    """For active firms with no crawled URL yet, fetch the homepage once (fetcher cache, robots, politeness) and
    remember the final domain in kv 'final_domain:<id>'. Returns how many were fetched."""
    db = ctx.db
    limit = DEFAULT_REDIRECTS_PER_NIGHT if limit is None else limit
    if limit <= 0 or getattr(ctx, "fetcher", None) is None:
        return 0
    rows = db.all(
        "SELECT f.id, f.website FROM firms f WHERE f.status IN ('found','verified') AND f.website IS NOT NULL "
        "AND f.form_url IS NULL AND f.fact_url IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='final_domain:'||f.id) ORDER BY f.id LIMIT ?", (limit,))
    n = 0
    for r in rows:
        if ctx.paused:
            break
        try:
            page = ctx.fetcher.get(r["website"])
            final = norm_domain(page.final_url) if (page.ok or page.final_url != page.url) else None
        except Exception:
            final = None
        db.kv_set(f"final_domain:{r['id']}", final or "")
        n += 1
    return n


# ------------------------------------------------------------------ Companies House owners (capped, cached)
def _ch_get(ctx, path: str, budget: dict) -> dict | None:
    """One Companies House API GET. None = stop for tonight (cap, auth, network, rate limit)."""
    if budget["left"] <= 0 or not getattr(ctx.settings, "companies_house_key", None):
        return None
    budget["left"] -= 1
    day_key = f"hygiene_ch_requests:{ctx.now().date().isoformat()}"
    ctx.db.kv_set(day_key, str(int(ctx.db.kv_get(day_key, "0") or 0) + 1))
    try:
        r = ctx.fetcher.client.get(API + path, auth=(ctx.settings.companies_house_key, ""),
                                   timeout=httpx.Timeout(20.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="hygiene_ch", data={"error": type(e).__name__})
        budget["left"] = 0
        return None
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="hygiene_ch", data={"status": r.status_code, "path": path})
        budget["left"] = 0
        return None
    return r.json()


def company_owners(ctx, company_no: str, budget: dict) -> list[dict] | None:
    """Corporate PSCs and corporate officers of a company: [{'name', 'number', 'kind'}]. Cached 90 days in kv
    'owners:<no>'. None = couldn't look it up tonight (try again another night)."""
    no = norm_company_no(company_no)
    if not no:
        return []
    key = f"owners:{no}"
    cached = ctx.db.kv_get(key)
    if cached:
        try:
            c = json.loads(cached)
            if datetime.fromisoformat(c["at"]) > datetime.now(timezone.utc) - timedelta(days=PSC_CACHE_DAYS):
                return c["owners"]
        except (ValueError, KeyError, TypeError):
            pass
    owners: list[dict] = []
    psc = _ch_get(ctx, f"/company/{no}/persons-with-significant-control", budget)
    if psc is None:
        return None
    for it in psc.get("items") or []:
        kind = it.get("kind") or ""
        if "corporate-entity" not in kind and "legal-person" not in kind:
            continue
        if it.get("ceased_on") or it.get("ceased"):
            continue
        ident = it.get("identification") or {}
        owners.append({"name": it.get("name") or "", "number": norm_company_no(ident.get("registration_number")),
                       "kind": "psc"})
    off = _ch_get(ctx, f"/company/{no}/officers", budget)
    if off is None:
        return None
    for it in off.get("items") or []:
        if not str(it.get("officer_role") or "").startswith("corporate") or it.get("resigned_on"):
            continue
        ident = it.get("identification") or {}
        owners.append({"name": it.get("name") or "", "number": norm_company_no(ident.get("registration_number")),
                       "kind": "officer"})
    ctx.db.kv_set(key, json.dumps({"at": datetime.now(timezone.utc).isoformat(), "owners": owners}))
    return owners


def _owner_blocked(ctx, owner: dict, chain_names: list[str], excluded_names) -> str | None:
    """Why this owner means 'never contact' (a chain / client / exclude-list name, or a firm we must not contact).
    excluded_names: a ClientGuard (all spellings), or a plain list of names."""
    name = owner.get("name") or ""
    if isinstance(excluded_names, ClientGuard):
        hit = excluded_names.match(name)
        if hit:
            return f"owned by {name} (exclude list: {hit[0]})"
    else:
        for x in excluded_names:
            if rules.matches_name(name, x):
                return f"owned by {name} (exclude list: {x})"
    for c in chain_names:
        if rules.matches_name(name, c):
            return f"owned by {name} (chain {c})"
    no = owner.get("number")
    if no:
        r = ctx.db.one("SELECT id, name, status FROM firms WHERE company_no IN (?,?) AND status IN "
                       "('dnc','approved','excluded') LIMIT 1", (no, no.lstrip("0")))
        if r:
            return f"owned by {name}, which is firm {r['id']} ({r['status']})"
    return None


def check_owners(ctx, limit: int | None = None) -> dict:
    """Look up owners for firms with a company number (best leads first), exclude group-owned brands of chains /
    clients / do-not-contact firms. Returns counts and the owner->firm links found (for dedupe)."""
    db = ctx.db
    per_night = int((ctx.tunables.get("hygiene", default={}) or {}).get("psc_per_night", DEFAULT_PSC_PER_NIGHT))
    limit = per_night if limit is None else limit
    budget = {"left": 2 * limit}
    out = {"looked_up": 0, "excluded": 0, "links": []}
    if limit <= 0 or not getattr(ctx.settings, "companies_house_key", None):
        return out
    chain_names = list(CHAIN_NAMES)
    excluded_names = ClientGuard(guard_names(ctx))
    rows = db.all(
        "SELECT id, name, domain, company_no, status FROM firms WHERE company_no IS NOT NULL AND company_no!='' "
        "AND status IN ('found','verified','contacted') "
        "ORDER BY CASE status WHEN 'verified' THEN 0 WHEN 'contacted' THEN 1 ELSE 2 END, "
        "CASE channel WHEN 'form' THEN 0 ELSE 1 END, COALESCE(score,0) DESC, id")
    for r in rows:
        if ctx.paused or budget["left"] <= 0:
            break
        cached = db.kv_get(f"owners:{norm_company_no(r['company_no'])}")
        owners = company_owners(ctx, r["company_no"], budget)
        if owners is None:
            break
        if not cached:
            out["looked_up"] += 1
        for o in owners:
            why = _owner_blocked(ctx, o, chain_names, excluded_names)
            if why:
                exclude(ctx, r["id"], why)
                out["excluded"] += 1
                break
            if o.get("number"):
                out["links"].append((r["id"], o["number"]))
        if out["looked_up"] >= limit:
            break
    return out


def exclude(ctx, firm_id: int, why: str) -> None:
    """Group-owned brand of a chain / client: never contact (status 'excluded' + domain suppressed)."""
    db = ctx.db
    f = db.one("SELECT id, domain, status, reject_reason FROM firms WHERE id=?", (firm_id,))
    if f is None or f["status"] in LOCKED:
        return
    db.kv_set(f"hygiene_prev:{firm_id}", json.dumps({"status": f["status"], "reject_reason": f["reject_reason"]}))
    db.execute("UPDATE firms SET status='excluded', reject_reason=?, updated_at=datetime('now') WHERE id=?",
               (why[:300], firm_id))
    if f["domain"]:
        db.suppress("domain", f["domain"], f"group-owned: {why}"[:300], "hygiene")
    db.log_event("excluded", firm_id, "hygiene", {"why": why})


# ------------------------------------------------------------------ dedupe
_RANK_LOCKED = {"dnc": 0, "approved": 1, "replied": 2, "excluded": 3, "suppressed": 4}


def _effective_status(db, f) -> str:
    """A 'dup' row competes with its status from before it was marked. A firm rejected because it is on an
    exclude / do-not-contact list counts as 'suppressed': it anchors its group (its other sites stay untouched)."""
    if f["status"] == "rejected" and (f["reject_reason"] or "").startswith("suppressed"):
        return "suppressed"
    if f["status"] != "dup":
        return f["status"]
    try:
        return json.loads(db.kv_get(f"hygiene_prev:{f['id']}") or "{}").get("status") or "found"
    except ValueError:
        return "found"


def _last_touch(db, fid: int) -> str:
    return db.scalar("SELECT MAX(sent_at) FROM messages WHERE firm_id=? AND sent_at IS NOT NULL AND "
                     "(status='sent' OR (channel='form' AND status IN ('failed','sending')))", (fid,), "") or ""


def _keep_key(db, f) -> tuple:
    """Lower sorts first = the firm the group keeps."""
    st = _effective_status(db, f)
    if st in _RANK_LOCKED:
        return (0, _RANK_LOCKED[st], "", f["id"])
    if st == "contacted":
        return (1, 0, "", f["id"])
    if st == "verified":
        return (2, 0 if f["channel"] == "form" else 1, f"{1 - (f['score'] or 0):.4f}", f["id"])
    if st == "found":
        return (3, 0 if f["company_no"] else 1, "", f["id"])
    if st == "checking":
        return (4, 0, "", f["id"])
    return (5, 0, "", f["id"])                                            # rejected and anything else


def _pick_kept(db, members: list) -> object:
    contacted = [m for m in members if _effective_status(db, m) == "contacted"]
    locked = [m for m in members if _effective_status(db, m) in _RANK_LOCKED]
    if not locked and contacted:      # the one touched most recently carries the rotation clock
        return max(contacted, key=lambda m: (_last_touch(db, m["id"]), -m["id"]))
    return min(members, key=lambda m: _keep_key(db, m))


def find_groups(ctx, owner_links: list[tuple[int, str]] | None = None) -> tuple[list[list[int]], dict]:
    """Groups of firm ids that are one company. Returns (groups with 2+ members, reason per (a, b) root pair)."""
    db = ctx.db
    firms = db.all("SELECT id, name, domain, website, form_url, fact_url, postcode, company_no, phones, status "
                   "FROM firms")
    uf = _UF()
    why: dict[int, str] = {}
    area = _area_words(ctx)

    def link(ids: list[int], reason: str) -> None:
        ids = sorted(set(ids))
        for i in ids[1:]:
            if uf.find(ids[0]) != uf.find(i):
                why.setdefault(i, reason)
                why.setdefault(ids[0], reason)
            uf.union(ids[0], i)

    by_no: dict[str, list[int]] = defaultdict(list)
    by_site: dict[str, list[int]] = defaultdict(list)
    by_phone: dict[str, list[int]] = defaultdict(list)
    by_name_pc: dict[tuple, list[int]] = defaultdict(list)
    by_name: dict[str, list[int]] = defaultdict(list)
    reg_to_ids: dict[str, set[int]] = defaultdict(set)
    final = {int(r["key"].split(":", 1)[1]): r["value"] for r in
             db.all("SELECT key, value FROM kv WHERE key LIKE 'final_domain:%' AND value!=''")}
    for f in firms:
        uf.find(f["id"])
        no = norm_company_no(f["company_no"])
        if no:
            by_no[no].append(f["id"])
        sites = {site_key(x) for x in (f["domain"], f["website"], f["form_url"], f["fact_url"], final.get(f["id"]))}
        for s in sites - {None}:
            by_site[s].append(f["id"])
            reg_to_ids[s].add(f["id"])
        try:
            phones = json.loads(f["phones"] or "[]")
        except ValueError:
            phones = []
        for p in {norm_phone(p) for p in phones} - {None}:
            by_phone[p].append(f["id"])
        nk = name_key(f["name"])
        if nk and distinctive(f["name"], area):
            pc = norm_postcode(f["postcode"])
            if pc:
                by_name_pc[(nk, pc)].append(f["id"])
            if len(distinctive(f["name"], area)) >= 2 and len(nk) >= 10:
                by_name[nk].append(f["id"])
    for k, ids in by_no.items():
        if len(ids) > 1:
            link(ids, f"same company number {k}")
    for k, ids in by_site.items():
        if len(set(ids)) > 1:
            link(ids, f"same website {k}")
    for k, ids in by_phone.items():
        if 1 < len(set(ids)) <= MAX_PHONE_SHARE:
            link(ids, "same phone number")
    for (nk, pc), ids in by_name_pc.items():
        if len(ids) > 1:
            link(ids, f"same name and postcode ({pc})")
    for nk, ids in by_name.items():
        if len(ids) > 1:
            link(ids, f"same name '{nk}'")
    # a contact email on another firm's own domain (e.g. a branch site listing info@head-office.co.uk)
    for r in db.all("SELECT firm_id, email FROM contacts"):
        dom = norm_domain(r["email"])
        if not dom or dom in rules.FREEMAIL:
            continue
        others = reg_to_ids.get(site_key(dom)) or set()
        if others and r["firm_id"] not in others:
            link([r["firm_id"], *others], f"email on {site_key(dom)}")
    # owner (PSC / corporate officer) that is itself one of our firms: from every cached owner lookup, so the link
    # holds on later nights too (a 'dup' isn't looked up again)
    for r in db.all("SELECT key, value FROM kv WHERE key LIKE 'owners:%'"):
        ids = by_no.get(r["key"].split(":", 1)[1]) or []
        if not ids:
            continue
        try:
            owners = json.loads(r["value"] or "{}").get("owners") or []
        except ValueError:
            continue
        for o in owners:
            parent = by_no.get(norm_company_no(o.get("number")) or "") or []
            if parent:
                link([*ids, *parent], f"owned by company {o.get('number')}")
    for fid, owner_no in owner_links or []:
        parent = by_no.get(norm_company_no(owner_no) or "") or []
        if parent:
            link([fid, *parent], f"owned by company {owner_no}")
    groups: dict[int, list[int]] = defaultdict(list)
    for f in firms:
        groups[uf.find(f["id"])].append(f["id"])
    multi = [sorted(g) for g in groups.values() if len(g) > 1]
    return multi, why


def _restore(db, fid: int, group: list[int]) -> None:
    try:
        prev = json.loads(db.kv_get(f"hygiene_prev:{fid}") or "{}")
    except ValueError:
        prev = {}
    db.execute("UPDATE firms SET status=?, reject_reason=?, updated_at=datetime('now') WHERE id=? AND status='dup'",
               (prev.get("status") or "found", prev.get("reject_reason"), fid))
    db.kv_set(f"dup_of:{fid}", None)
    db.log_event("dup_restored", fid, "hygiene", {"group": group})


def apply_groups(ctx, groups: list[list[int]], why: dict[int, str]) -> dict:
    """Keep one firm per group; mark the other active ones 'dup' (kv 'dup_of:<id>'); restore a 'dup' that is now
    the best of its group. Never touches locked (human-outcome) or rejected rows."""
    db = ctx.db
    out = {"groups": len(groups), "marked_dup": 0, "restored": 0, "repointed": 0}
    grouped = {i for g in groups for i in g}
    for r in db.all("SELECT id FROM firms WHERE status='dup'"):
        if r["id"] not in grouped:                 # nothing links it to another firm any more
            _restore(db, r["id"], [r["id"]])
            out["restored"] += 1
    for ids in groups:
        members = db.all(f"SELECT * FROM firms WHERE id IN ({','.join('?' * len(ids))})", ids)
        kept = _pick_kept(db, members)
        if kept["status"] == "dup":
            _restore(db, kept["id"], ids)
            out["restored"] += 1
        for m in members:
            if m["id"] == kept["id"]:
                continue
            reason = why.get(m["id"]) or why.get(kept["id"]) or "same company"
            if m["status"] == "dup":
                if db.kv_get(f"dup_of:{m['id']}") != str(kept["id"]):
                    db.kv_set(f"dup_of:{m['id']}", str(kept["id"]))
                    db.execute("UPDATE firms SET reject_reason=? WHERE id=?",
                               (f"duplicate of firm {kept['id']} ({reason})"[:300], m["id"]))
                    out["repointed"] += 1
                continue
            if m["status"] not in ACTIVE:
                continue
            db.kv_set(f"hygiene_prev:{m['id']}", json.dumps({"status": m["status"],
                                                               "reject_reason": m["reject_reason"]}))
            db.kv_set(f"dup_of:{m['id']}", str(kept["id"]))
            # the 'status=?' guard: if the check lane changed the row meanwhile, leave it for the next night
            cur = db.execute("UPDATE firms SET status='dup', reject_reason=?, updated_at=datetime('now') "
                             "WHERE id=? AND status=?",
                             (f"duplicate of firm {kept['id']} ({reason})"[:300], m["id"], m["status"]))
            if cur.rowcount:
                db.log_event("dup", m["id"], "hygiene", {"kept": kept["id"], "reason": reason,
                                                          "was": m["status"]})
                out["marked_dup"] += 1
    return out


def mirror_touches(ctx) -> int:
    """Every send/reply that reached a 'dup' firm counts for its kept firm: one contact_history row per message,
    under the kept firm's domain (idempotent: source 'dup:<dup id>:msg:<message id>')."""
    db = ctx.db
    n = 0
    rows = db.all(
        "SELECT m.id mid, m.firm_id, m.channel, m.sent_at, k.value kept_id FROM messages m "
        "JOIN firms f ON f.id=m.firm_id AND f.status='dup' "
        "JOIN kv k ON k.key='dup_of:'||m.firm_id AND k.value IS NOT NULL AND k.value!='' "
        "WHERE m.sent_at IS NOT NULL AND (m.status='sent' OR (m.channel='form' AND m.status IN ('failed','sending')))")
    for r in rows:
        kept = db.one("SELECT id, name, domain FROM firms WHERE id=?", (int(r["kept_id"]),))
        if kept is None or not kept["domain"]:
            continue
        src = f"dup:{r['firm_id']}:msg:{r['mid']}"
        replied = 1 if db.one("SELECT 1 FROM replies WHERE firm_id=? AND category NOT IN "
                              "('bounce','ooo','autoack','newsletter')", (r["firm_id"],)) else 0
        have = db.one("SELECT id, domain, replied FROM contact_history WHERE source=?", (src,))
        if have:
            if have["domain"] != kept["domain"] or have["replied"] != replied:
                db.execute("UPDATE contact_history SET domain=?, firm_name=?, replied=? WHERE id=?",
                           (kept["domain"], kept["name"], replied, have["id"]))
            continue
        db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                  "VALUES (?,?,?,?,?,?)", (kept["domain"], kept["name"], r["channel"], (r["sent_at"] or "")[:10],
                                          src, replied))
        n += 1
    # contact history recorded under the dup's own domain (e.g. Ray's 8-10 Dec forms) counts for the kept firm too
    for r in db.all(
            "SELECT h.*, f.id dup_id, k.value kept_id FROM contact_history h "
            "JOIN firms f ON f.domain=h.domain AND f.status='dup' "
            "JOIN kv k ON k.key='dup_of:'||f.id AND k.value IS NOT NULL AND k.value!='' "
            "WHERE h.source NOT LIKE 'dup:%' AND h.source!='forms_used:worked_not_sent'"):   # not a touch
        kept = db.one("SELECT id, name, domain FROM firms WHERE id=?", (int(r["kept_id"]),))
        if kept is None or not kept["domain"] or kept["domain"] == r["domain"]:
            continue
        src = f"dup:{r['dup_id']}:ch:{r['id']}"
        have = db.one("SELECT id, domain FROM contact_history WHERE source=?", (src,))
        if have:
            if have["domain"] != kept["domain"]:
                db.execute("UPDATE contact_history SET domain=?, firm_name=? WHERE id=?",
                           (kept["domain"], kept["name"], have["id"]))
            continue
        db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                  "VALUES (?,?,?,?,?,?)", (kept["domain"], kept["name"], r["channel"], r["contacted_on"],
                                          src, r["replied"]))
        n += 1
    return n


def dedupe(ctx, owner_links: list[tuple[int, str]] | None = None) -> dict:
    _ensure(ctx.db)
    groups, why = find_groups(ctx, owner_links)
    out = apply_groups(ctx, groups, why)
    out["mirrored"] = mirror_touches(ctx)
    return out


# ------------------------------------------------------------------ client guard
# Ray's clients, partners, warm leads, group-owned brands and everyone on the exclude / do-not-contact lists must
# never get a cold form or email, under any spelling. client_guard() runs nightly before dedupe.
PROPERTY_WORDS = {"block", "blocks", "property", "properties", "estate", "estates", "lettings", "letting",
                  "management", "managing", "residential", "leasehold", "homes", "housing", "facilities", "lets"}
OWNER_TRIGGER = re.compile(
    r"\b(?:(?:is\s+)?(?:a\s+)?part\s+of|(?:a\s+)?member\s+of|(?:a\s+)?subsidiary\s+of|(?:wholly\s+)?owned\s+by|"
    r"(?:a\s+)?division\s+of|(?:a\s+)?trading\s+(?:name|style)\s+of|(?:a\s+)?brand\s+of|operated\s+by|"
    r"managed\s+by|acquired\s+by)\s+(?:the\s+)?(.{1,70})")
A_COMPANY = re.compile(r"\ban?\s+((?:[a-z0-9]+\s+){0,3}[a-z0-9]+)\s+(?:group\s+)?(?:company|business|brand)\b")
DEFAULT_GUARD_PAGES = 200
GUARD_RECHECK_DAYS = 30
DEFAULT_CLIENT_LOOKUPS = 40


class ClientGuard:
    """All the ways a guarded name can appear. match(name, domain) -> (label, how) or None."""

    def __init__(self, names: list[str]):
        self.entries: list[dict] = []
        self.index: dict[str, set[int]] = defaultdict(set)
        seen: dict[str, str] = {}
        for n in names:                      # one entry per name, whatever the case (first spelling wins)
            if n and n.strip() and n.strip().lower() not in seen:
                seen[n.strip().lower()] = n.strip()
        for label in seen.values():
            phrases: set[str] = set()
            initials: set[str] = set()
            tokens: tuple = ()
            for v in rules.name_variants(label):
                if not v:
                    continue
                phrases.add(v)
                phrases.add(" ".join(t for t in v.split() if t != "and"))           # '&'/'and' optional
                phrases.add(rules.fold_name(v))                                     # BLOCKB R1: plural / singular
                dist = [t for t in v.split() if t not in rules.GENERIC_WORDS and t != "and"]
                words = tuple(dict.fromkeys(t for t in dist if len(t) >= 3))    # 'J J Homes' has no such words
                if len(words) >= 2:
                    tokens = words
                if (" and " in f" {v} " or "&" in label) and 2 <= len(dist) <= 4:   # partnership names: 'R&R'
                    letters = [t[0] for t in dist]
                    initials |= {"".join(letters), " ".join(letters),
                                 " ".join(letters[:-1]) + " and " + letters[-1]}
            phrases = {x for x in phrases if x}
            i = len(self.entries)
            self.entries.append({"label": label, "phrases": phrases, "tokens": tokens, "initials": initials})
            for x in phrases | initials:
                self.index[x.split()[0]].add(i)
            for t in tokens:
                self.index[t].add(i)

    def match(self, name: str | None, domain: str | None = None) -> tuple[str, str] | None:
        n = rules.norm_name(name)
        if not n:
            return None
        hay = f" {n} | {rules.fold_name(n)} "               # BLOCKB R1: the folded name too ('LMV Properties')
        toks = set(n.split()) | set(rules.fold_name(n).split())
        cands = set().union(*(self.index.get(t, set()) for t in toks)) if toks else set()
        for i in sorted(cands):
            e = self.entries[i]
            if any(f" {ph} " in hay for ph in e["phrases"]):
                return e["label"], "name"
            if e["tokens"] and all(t in toks for t in e["tokens"]):
                return e["label"], "name words"
            for ini in e["initials"]:
                # initials alone are weak evidence: they count only with a property word in the name
                # ('R&R Block Management' yes; 'R&R Ltd', 'ABC Gone' no). Known domains are on the exclude list.
                if f" {ini} " in f" {n} " and toks & PROPERTY_WORDS:   # the name as written (not the folded one)
                    return e["label"], f"initials '{ini.upper()}'"
        return None

    def owner_in_text(self, html: str | None) -> tuple[str, str] | None:
        """'part of the Foxtons Group', 'a member of the Rendall & Rittner group', 'a Foxtons company' ..."""
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html or "", flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"&amp;|&#0?38;", "&", text)
        low = " ".join(text.lower().replace("&", " and ").split())
        for m in OWNER_TRIGGER.finditer(low):
            hit = self.match(m.group(1))
            if hit:
                return hit[0], f"site says '{m.group(0)[:60].strip()}'"
        for m in A_COMPANY.finditer(low):
            hit = self.match(m.group(1))
            if hit:
                return hit[0], f"site says '{m.group(0)[:60].strip()}'"
        return None


def guard_names(ctx) -> list[str]:
    from .importer import NEVER_COLD_NAMES
    names = [r["value"] for r in ctx.db.all("SELECT value FROM suppression WHERE kind='name' AND cleared IS NULL")]
    return [*NEVER_COLD_NAMES, *names]


def _ch_search(ctx, q: str, budget: dict) -> list[dict] | None:
    if budget["left"] <= 0 or not getattr(ctx.settings, "companies_house_key", None):
        return None
    budget["left"] -= 1
    try:
        r = ctx.fetcher.client.get(API + "/search/companies", params={"q": q, "items_per_page": 10},
                                   auth=(ctx.settings.companies_house_key, ""), timeout=httpx.Timeout(20.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="hygiene_ch", data={"error": type(e).__name__})
        budget["left"] = 0
        return None
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="hygiene_ch", data={"status": r.status_code, "path": "search"})
        budget["left"] = 0
        return None
    return r.json().get("items") or []


def client_numbers(ctx, guard: ClientGuard, limit: int | None = None) -> dict[str, str]:
    """Companies House numbers of guarded names (cached 90 days in kv 'client_no:<label>'), looked up by name with a
    nightly cap. A result counts only if its title is the guarded name plus generic/legal words."""
    db = ctx.db
    cfg = ctx.tunables.get("hygiene", default={}) or {}
    limit = int(cfg.get("client_lookups_per_night", DEFAULT_CLIENT_LOOKUPS)) if limit is None else limit
    budget = {"left": limit}
    out: dict[str, str] = {}
    for e in guard.entries:
        key = f"client_no:{e['label'].lower()}"
        cached = db.kv_get(key)
        if cached:
            try:
                c = json.loads(cached)
                fresh = datetime.fromisoformat(c["at"]) > datetime.now(timezone.utc) - timedelta(days=PSC_CACHE_DAYS)
            except (ValueError, KeyError, TypeError):
                c, fresh = {"numbers": []}, False
            for no in c.get("numbers", []):
                out[no] = e["label"]
            if fresh:
                continue
        if budget["left"] <= 0 or not getattr(ctx.settings, "companies_house_key", None):
            continue
        items = _ch_search(ctx, e["label"], budget)
        if items is None:
            continue
        nums = []
        for it in items:
            title = rules.norm_name(it.get("title"))
            if it.get("company_status") not in (None, "active"):
                continue
            hit = any(f" {ph} " in f" {title} " for ph in e["phrases"]) and \
                set(title.split()) - {t for ph in e["phrases"] for t in ph.split()} <= (rules.GENERIC_WORDS | LEGALISH)
            no = norm_company_no(it.get("company_number"))
            if hit and no:
                nums.append(no)
                out[no] = e["label"]
        db.kv_set(key, json.dumps({"at": datetime.now(timezone.utc).isoformat(), "numbers": nums}))
    return out


MAX_SHARED_PHONE = 4     # same limit dedupe uses: more firms on one number = a switchboard


def client_guard(ctx, pages: int | None = None, source: str | None = None) -> dict:
    """Mark every firm that is (or belongs to) a guarded client / partner / excluded name as 'excluded'.
    Name variants, known domains (+ redirect targets), homepage ownership lines, Companies House numbers, corporate
    owners (PSC / corporate officers, from the owners cache) and shared phone numbers."""
    db = ctx.db
    _ensure(db)
    guard = ClientGuard(guard_names(ctx))
    cfg = ctx.tunables.get("hygiene", default={}) or {}
    pages = int(cfg.get("guard_pages_per_night", DEFAULT_GUARD_PAGES)) if pages is None else pages
    out = {"checked": 0, "excluded": 0, "pages": 0, "by": defaultdict(int)}
    numbers = client_numbers(ctx, guard)
    # numbers and phones of firms already known to be guarded (rejected by an exclude list, or excluded)
    known = db.all("SELECT company_no, phones FROM firms WHERE status='excluded' OR "
                   "(status='rejected' AND reject_reason LIKE 'suppressed%')")
    for r in known:
        no = norm_company_no(r["company_no"])
        if no:
            numbers.setdefault(no, "a guarded firm")
    phones: dict[str, str] = {}
    for r in db.all("SELECT value FROM suppression WHERE kind='phone' AND cleared IS NULL"):
        p = norm_phone(r["value"])
        if p:
            phones[p] = "a do-not-contact number"
    # A guarded firm's phone only counts when few firms share it (a switchboard, virtual office or shared
    # landing-page number would otherwise exclude dozens of unrelated firms), and never from a firm that was itself
    # excluded through a phone match (no cascade). Do-not-contact numbers above always count.
    share: dict[str, int] = defaultdict(int)
    for r in db.all("SELECT phones FROM firms WHERE phones IS NOT NULL AND phones NOT IN ('', '[]')"):
        try:
            for p in {norm_phone(x) for x in json.loads(r["phones"] or "[]")}:
                if p:
                    share[p] += 1
        except ValueError:
            pass
    seeds = db.all("SELECT phones FROM firms WHERE (status='excluded' AND COALESCE(reject_reason,'') NOT LIKE "
                   "'%phone number is%') OR (status='rejected' AND reject_reason LIKE 'suppressed%')")
    for r in seeds:
        try:
            for p in json.loads(r["phones"] or "[]"):
                q = norm_phone(p)
                if q and share.get(q, 0) <= MAX_SHARED_PHONE:
                    phones.setdefault(q, "a guarded firm's number")
        except ValueError:
            pass
    owners = {}
    for r in db.all("SELECT key, value FROM kv WHERE key LIKE 'owners:%'"):
        try:
            owners[r["key"].split(":", 1)[1]] = json.loads(r["value"] or "{}").get("owners") or []
        except ValueError:
            pass
    final = {int(r["key"].split(":", 1)[1]): r["value"] for r in
             db.all("SELECT key, value FROM kv WHERE key LIKE 'final_domain:%' AND value!=''")}
    page_left = pages
    rows = db.all("SELECT * FROM firms WHERE status IN ('found','verified','contacted','dup') "
                  + ("AND source=? " if source else "") +
                  "ORDER BY CASE status WHEN 'verified' THEN 0 WHEN 'contacted' THEN 1 WHEN 'found' THEN 2 ELSE 3 END, "
                  "CASE channel WHEN 'form' THEN 0 ELSE 1 END, COALESCE(score,0) DESC, id", (source,) if source else ())
    for f in rows:
        if ctx.paused:
            break
        out["checked"] += 1
        why = None
        hit = guard.match(f["name"], f["domain"])
        if hit:
            why = (f"{hit[1]} matches {hit[0]}", "name")
        if not why:
            for d in (f["domain"], norm_domain(f["website"]), norm_domain(f["form_url"]), final.get(f["id"])):
                x = rules.suppressed_domain(db, d) if d else None
                if x:
                    why = (f"website {d} is on the exclude list ({x})", "domain")
                    break
        no = norm_company_no(f["company_no"])
        if not why and no and no in numbers:
            why = (f"company number {no} is {numbers[no]}", "company number")
        if not why and no:
            for o in owners.get(no, []):
                h = guard.match(o.get("name"))
                on = norm_company_no(o.get("number"))
                if h or (on and on in numbers):
                    why = (f"owned by {o.get('name')} ({h[0] if h else numbers[on]})", "owner")
                    break
        if not why:
            try:
                ph = [norm_phone(p) for p in json.loads(f["phones"] or "[]")]
            except ValueError:
                ph = []
            for p in ph:
                if p and p in phones:
                    why = (f"phone number is {phones[p]}", "phone")
                    break
        if not why and page_left > 0 and f["website"] and f["status"] != "dup":
            last = db.kv_get(f"guard_page:{f['id']}")
            stale = not last or last < (ctx.now().date() - timedelta(days=GUARD_RECHECK_DAYS)).isoformat()
            if stale:
                page_left -= 1
                out["pages"] += 1
                try:
                    page = ctx.fetcher.get(f["website"])
                    text = page.text if page.ok else ""
                except Exception:
                    text = ""
                db.kv_set(f"guard_page:{f['id']}", ctx.now().date().isoformat())
                h = guard.owner_in_text(text)
                if h:
                    why = (f"{h[1]} ({h[0]})", "homepage")
        if why:
            exclude(ctx, f["id"], f"client guard: {why[0]}")
            out["excluded"] += 1
            out["by"][why[1]] += 1
    out["by"] = dict(out["by"])
    db.log_event("client_guard", source="hygiene", data=out)
    return out


# ------------------------------------------------------------------ rotation spread (Ray's 8-10 Dec wave)
DEFAULT_ROTATION_SHARE = 0.4      # rotation may take at most this share of a day's forms cap
DEFAULT_MAX_PUSH = 3              # working days a firm's rotation may be pushed back


def working_days(ctx, start: date, n: int) -> list[date]:
    """The next n form-sending days from `start` (inclusive): the forms window's days (forms.window, 24/7 since Ray's
    15 Dec message; else the email send_window), England & Wales bank holidays excluded unless the window says
    skip_bank_holidays: false (cached list; no network)."""
    from .finder.tenders import bank_holidays
    from .forms.submit import forms_window
    win = forms_window(ctx)
    try:
        hols = bank_holidays(ctx, refresh=False) if win.get("skip_bank_holidays", True) else frozenset()
    except Exception:
        hols = frozenset()
    days_ok = tuple(win.get("days", (0, 1, 2, 3, 4)))
    out, d = [], start
    while len(out) < n:
        if d.weekday() in days_ok and d not in hols:
            out.append(d)
        d += timedelta(days=1)
    return out


def natural_due(ctx, firm) -> date | None:
    """When a firm's 2-week rotation form is next allowed (same rules as the send gate), or None if it isn't a
    rotation firm (never had a form, replied, ...)."""
    from .checker.gate import touches
    past, replied = touches(ctx, firm)
    if replied or not past or not any(ch == "form" for _, ch in past):
        return None
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    gap = int(ctx.limits.get("contact_rules", "min_days_between_messages", default=30))
    last, ch = past[-1]
    return last + timedelta(days=rot if ch == "form" else max(rot, gap))


def rotation_candidates(ctx) -> list[tuple[int, date, date]]:
    """[(firm id, natural due date, last touch date)] for firms that will rotate (usable no-CAPTCHA form)."""
    from .checker.check import usable_form
    from .checker.gate import touches
    out = []
    for f in ctx.db.all("SELECT * FROM firms WHERE status IN ('verified','contacted') AND form_url IS NOT NULL "
                        "AND is_corporate=1"):
        try:
            notes = json.loads(f["form_notes"] or "{}")
        except ValueError:
            notes = {}
        if notes.get("captcha") or not usable_form(notes):
            continue
        due = natural_due(ctx, f)
        if due is None:
            continue
        out.append((f["id"], due, touches(ctx, f)[0][-1][0]))
    return out


def rotation_spread(ctx, horizon: int = 40) -> dict:
    """Stop one day's rotation wave crowding out new firms: at most `rotation_share` of the forms cap per send day.
    Overflow (newest contacts first) is pushed to the next send days, at most `rotation_max_push` working days after
    its own due day (kv 'rot_defer:<id>' = the planned date; never earlier than the 14-day rule). Recomputed
    nightly from scratch, so it adapts as firms are checked, sent, or crossed off."""
    from .forms.caps import forms_cap_today
    db = ctx.db
    cfg = ctx.tunables.get("hygiene", default={}) or {}
    share = float(cfg.get("rotation_share", DEFAULT_ROTATION_SHARE))
    max_push = int(cfg.get("rotation_max_push", DEFAULT_MAX_PUSH))
    quota = max(1, int(forms_cap_today(ctx) * share))
    today = ctx.now().date()
    days = working_days(ctx, today, horizon)
    first_day: dict[int, date] = {}
    last_touch: dict[int, date] = {}
    for fid, due, last in rotation_candidates(ctx):
        d = next((x for x in days if x >= max(due, today)), None)
        if d is None:
            continue                                 # due beyond the planning horizon
        first_day[fid], last_touch[fid] = d, last
    by_day: dict[date, list[int]] = defaultdict(list)
    for fid, d in first_day.items():
        by_day[d].append(fid)
    plan: dict[int, date] = {}
    over: dict[str, int] = {}
    for i, d in enumerate(days):
        bucket = sorted(by_day.get(d, []), key=lambda f: (last_touch[f], f))      # oldest contact first
        keep, carry = bucket[:quota], bucket[quota:]
        for f in keep:
            plan[f] = d
        if not carry:
            continue
        nxt = days[i + 1] if i + 1 < len(days) else None
        for f in carry:
            limit = days[min(days.index(first_day[f]) + max_push, len(days) - 1)]
            if nxt is None or d >= limit:
                plan[f] = d                          # pushed as far as allowed: goes today even over the quota
                over[d.isoformat()] = over.get(d.isoformat(), 0) + 1
            else:
                by_day[nxt].append(f)
    deferred = 0
    planned = set(plan)
    for fid, d in plan.items():
        key = f"rot_defer:{fid}"
        if d > first_day[fid]:
            if db.kv_get(key) != d.isoformat():
                db.kv_set(key, d.isoformat())
            deferred += 1
        elif db.kv_get(key):
            db.kv_set(key, None)
    for r in db.all("SELECT key FROM kv WHERE key LIKE 'rot_defer:%' AND value IS NOT NULL"):
        fid = int(r["key"].split(":", 1)[1])
        if fid not in planned:                       # no longer a rotation firm (sent, crossed off, ...)
            db.kv_set(r["key"], None)
    per_day: dict[str, int] = defaultdict(int)
    natural: dict[str, int] = defaultdict(int)
    for fid, d in plan.items():
        per_day[d.isoformat()] += 1
        natural[first_day[fid].isoformat()] += 1
    out = {"quota": quota, "firms": len(plan), "deferred": deferred, "over_quota": over,
           "due_by_day": dict(sorted(natural.items())), "planned_by_day": dict(sorted(per_day.items()))}
    db.log_event("rotation_spread", source="hygiene", data=out)
    return out


def forms_used_pass(ctx, pages: int = 0) -> dict:
    """Client-guard + dedupe pass over Ray's 8-10 Dec form firms (source 'forms_used'), with counts."""
    g = client_guard(ctx, pages=pages, source="forms_used")
    d = dedupe(ctx)
    counts = {r["status"]: r["n"] for r in ctx.db.all(
        "SELECT status, COUNT(*) n FROM firms WHERE source='forms_used' GROUP BY status")}
    return {"guard_excluded_now": g["excluded"], "guard_by": g["by"], "dedupe": d, "status": counts,
            "total": sum(counts.values())}


# ------------------------------------------------------------------ the nightly job
def run_nightly(ctx) -> dict:
    """Owners (capped), redirects (capped), dedupe, touch mirroring. Logs one 'hygiene_run' event."""
    _ensure(ctx.db)
    if ctx.paused:
        return {"skipped": "paused"}
    cfg = ctx.tunables.get("hygiene", default={}) or {}
    out: dict = {}
    try:
        out["redirects"] = resolve_redirects(ctx, int(cfg.get("redirects_per_night", DEFAULT_REDIRECTS_PER_NIGHT)))
    except Exception as e:                    # one failing step never stops the rest
        out["redirects_error"] = type(e).__name__
    links: list = []
    try:
        own = check_owners(ctx)
        links = own.pop("links", [])
        out.update({"owners_looked_up": own["looked_up"], "excluded": own["excluded"]})
    except Exception as e:
        out["owners_error"] = type(e).__name__
    try:
        g = client_guard(ctx)
        out.update({"guard_excluded": g["excluded"], "guard_pages": g["pages"]})
    except Exception as e:
        out["guard_error"] = type(e).__name__
    out.update(dedupe(ctx, links))
    try:
        sp = rotation_spread(ctx)
        out.update({"rotation_deferred": sp["deferred"], "rotation_quota": sp["quota"]})
    except Exception as e:
        out["spread_error"] = type(e).__name__
    ctx.db.log_event("hygiene_run", source="hygiene", data=out)
    return out


# ------------------------------------------------------------------ for reports / Telegram / dashboard
def dup_of(ctx, firm_id: int) -> int | None:
    v = ctx.db.kv_get(f"dup_of:{firm_id}")
    return int(v) if v and v.isdigit() else None


def summary(ctx, days: int = 1) -> str:
    """Short plain-English lines for the daily report or a /dups command."""
    db = ctx.db
    total_dup = db.scalar("SELECT COUNT(*) FROM firms WHERE status='dup'", (), 0)
    total_exc = db.scalar("SELECT COUNT(*) FROM firms WHERE status='excluded'", (), 0)
    new_dup = db.scalar("SELECT COUNT(*) FROM events WHERE type='dup' AND ts>=datetime('now', ?)",
                        (f"-{days} days",), 0)
    new_exc = db.scalar("SELECT COUNT(*) FROM events WHERE type='excluded' AND ts>=datetime('now', ?)",
                        (f"-{days} days",), 0)
    lines = [f"🧹 Duplicates: {total_dup} firms merged into their main firm (+{new_dup} new) · "
             f"group-owned excluded: {total_exc} (+{new_exc} new)"]
    for r in db.all("SELECT e.firm_id, e.data, f.name FROM events e JOIN firms f ON f.id=e.firm_id "
                    "WHERE e.type IN ('dup','excluded') AND e.ts>=datetime('now', ?) ORDER BY e.id DESC LIMIT 3",
                    (f"-{days} days",)):
        d = json.loads(r["data"] or "{}")
        if "kept" in d:
            k = db.one("SELECT name FROM firms WHERE id=?", (d["kept"],))
            lines.append(f"   {r['name'][:40]} → same as {(k['name'] if k else d['kept'])[:40]} ({d.get('reason', '')})")
        else:
            lines.append(f"   {r['name'][:40]}: {d.get('why', '')[:80]}")
    return "\n".join(lines)
