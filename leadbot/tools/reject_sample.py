"""Read-only: what did the checker see on the firms it rejected? (agent 12, 15 Dec: 1456 checked in 3 h, only 129
form-ready; 1002 rejected.)

    python -m leadbot.tools.reject_sample --reason pecr|segment|fact|area|blocked [--n 25] [--hours 6] [--ch]
    python -m leadbot.tools.reject_sample --reason segment|pecr|fact --summary [--n 400] [--hours 6] [--ch]
    python -m leadbot.tools.reject_sample --count [--n 1000] [--ch] [--ch-max 600]

Sample mode prints, for the most recent rejects with that reason: firm name, domain, source, the stored reason,
and what the checker saw on the firm's pages: the legal / footer line, company numbers and postcodes (old and new
patterns), Companies House names that would be tried, segment words per segment, and every candidate fact with
the reason it was dropped. Then where the firm would stop with today's fixes. --summary instead counts the rejects
by what kind of firm the site looks like (segment), what corporate proof it shows (pecr) or why every candidate
fact was dropped (fact), with how many get past that stop now.

Count mode replays the last N rejects twice (code as before 15 Dec, and with each fix of leadbot.checker.fixflags
on its own, and all together) and counts how many would get past their old reject and how many would come out
form-ready.

Only reads. The database is opened read-only; pages come from the crawl cache on disk (no web requests: a page
that wasn't cached is simply missing); no AI calls (the no-AI fact fallback is used); Companies House only with
--ch (read-only look-ups, at most --ch-max, cached for the run). No message bodies, email addresses or phone
numbers are printed: they show as [email] / [phone]; text about a person is hidden.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

REASONS = {
    "pecr": "not confirmed corporate%",
    "segment": "no target segment fit%",
    "fact": "no verifiable fact%",
    "area": "area unknown%",
    "blocked": "site unreachable or blocks bots%",
}
STAGES = ["blocked", "group/chain", "segment", "competitor", "portal", "area", "pecr", "corporate (needs Companies House)",
          "fact", "no usable form", "form-ready"]
EMAIL = re.compile(r"[\w.%+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?:\+44\s?(?:\(0\)\s?)?|\b0)\d(?:[\s-]?\d){8,9}\b")


def mask(s: str | None, n: int = 160) -> str:
    s = " ".join((s or "").split())
    s = PHONE.sub("[phone]", EMAIL.sub("[email]", s))
    return s if len(s) <= n else s[: n - 1] + "…"


def reason_key(reason: str | None) -> str | None:
    r = reason or ""
    for k, like in REASONS.items():
        if r.startswith(like.rstrip("%")):
            return k
    return None


# ------------------------------------------------------------------ read-only plumbing
class CacheFetcher:
    """The crawl cache only: a page that isn't cached is 'not cached' (never fetched). Companies House only when
    allowed, memoised, at most `ch_max` calls."""

    def __init__(self, cache_dir: Path, ch_key: str | None = None, ch_max: int = 0):
        self.cache_dir = Path(cache_dir)
        self.ch_key, self.ch_max, self.ch_calls = ch_key, ch_max, 0
        self._memo: dict[str, object] = {}
        self._client = None

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def cached(self, url: str) -> bool:
        return self._cache_path(url).exists()

    def get(self, url: str, use_cache: bool = True):
        from ..http import Page
        cp = self._cache_path(url)
        if cp.exists():
            try:
                return Page(**json.loads(cp.read_text()))
            except Exception:
                pass
        return Page(url, url, 0, "", error="not cached")

    def get_json(self, url, params=None, headers=None, auth=None):
        import httpx
        key = url + "?" + json.dumps(params or {}, sort_keys=True)
        if key in self._memo:
            v = self._memo[key]
            if isinstance(v, Exception):
                raise v
            return v
        if not self.ch_key or self.ch_calls >= self.ch_max:
            raise httpx.ConnectError("Companies House look-ups off (use --ch)")
        if self._client is None:
            self._client = httpx.Client(timeout=20.0)
        self.ch_calls += 1
        time.sleep(0.5)                                   # well inside Companies House's 600 per 5 minutes
        try:
            r = self._client.get(url, params=params, auth=(self.ch_key, ""))
            r.raise_for_status()
            v = r.json()
        except httpx.HTTPError as e:
            self._memo[key] = e
            raise
        self._memo[key] = v
        return v


def ro_tunables(db, path: Path) -> dict:
    import yaml
    row = db.one("SELECT value FROM tunables WHERE key='all'") if db.one(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='tunables'") else None
    data = yaml.safe_load(Path(path).read_text()) if Path(path).exists() else {}
    if row:
        live = json.loads(row["value"])
        if int(data.get("version", 0) or 0) <= int(live.get("version", 0) or 0):
            data = live
    return data or {}


@contextmanager
def flags(on: set[str] | None):
    """None = everything as in production (all fixes on); a set = only those fixes on."""
    from ..checker import fixflags
    saved = dict(fixflags.ON)
    try:
        if on is not None:
            for k in fixflags.ON:
                fixflags.ON[k] = k in on
        yield
    finally:
        fixflags.ON.clear()
        fixflags.ON.update(saved)


def build_site(fetcher, firm):
    from ..checker.site import crawl
    from ..db import norm_domain
    domain = firm["domain"] or norm_domain(firm["website"])
    return crawl(fetcher, firm["website"], domain, name=firm["name"]) if domain else None


# ------------------------------------------------------------------ the checker's stages, read-only
def evaluate(ctx, firm, site, places: list[str], segs: dict) -> tuple[str, str]:
    """Where check._check would stop for this firm (no writes, no AI, contacts not looked at)."""
    from ..checker import check, rules
    if site is None or not site.pages:
        return "blocked", (site.error if site else "no website") or ""
    text = site.scan
    g = rules.group_or_chain(text)
    if g:
        return "group/chain", g
    segment, _ft, score, comp = rules.classify(site.strong, text)
    if segment is None:
        return "segment", f"score {score}"
    if float((segs.get(segment) or {}).get("weight", 0.5)) <= 0:
        return "segment", f"segment '{segment}' switched off"
    if comp >= 3 and comp > score and segment not in rules.FINDER_SELLER:
        return "competitor", f"competitor words {comp} > segment {score}"
    if rules.large_landlord(text) and segment == "core":
        return "portal", "large landlord"
    postcodes = list(site.postcodes) + ([firm["postcode"]] if firm["postcode"] else [])
    closeness, _pc, _place = rules.best_area(postcodes, places, site.strong + " " + text)
    if closeness == 0.0:
        return "area", "outside area" if postcodes else "area unknown"
    try:
        check._corporate(ctx, firm, site, firm["domain"] or "")
    except check.Reject as r:
        msg = str(r)
        if "retry later" in msg or "no Companies House key" in msg:
            return "corporate (needs Companies House)", msg
        return "pecr", msg
    fact = check._fact(ctx, firm["name"], site, places)
    if fact is None and (firm["source"] or "") != "forms_used":
        return "fact", ""
    if site.form_url and check.usable_form({**site.form_flags, "inspected": False}):
        return "form-ready", site.form_url
    return "no usable form", ""


# ------------------------------------------------------------------ what the checker saw (sample mode)
LEGAL_RE = re.compile(r"(?i)registered in|registered office|company (?:no|number|reg)|reg(?:istration)?\.? ?no|"
                      r"\bcrn\b|©|copyright|trading (?:name|style|as)|\bltd\b|limited|\bllp\b|\bplc\b")


def legal_line(site) -> str:
    best = ""
    for p in sorted(site.pages, key=lambda p: p.kind != "home"):
        hay = p.scan or p.text
        for m in LEGAL_RE.finditer(hay):
            a = max(0, m.start() - 60)
            seg = hay[a:a + 160]
            if len(LEGAL_RE.findall(seg)) > len(LEGAL_RE.findall(best)):
                best = seg
    return mask(best)


def segment_words(site) -> list[str]:
    from ..checker import rules
    strong, body = site.strong.lower(), site.scan.lower()
    out = []
    for seg, pats in rules.SEGMENT_RULES.items():
        for pat, label in pats + rules.EXTRA_SEGMENT_RULES.get(seg, []):
            s, b = len(re.findall(pat, strong)), len(re.findall(pat, body))
            if s or b:
                new = (pat, label) in rules.EXTRA_SEGMENT_RULES.get(seg, [])
                out.append(f"{seg}: {label} (title/meta/h1 {s}, pages {b}){' [new wording]' if new else ''}")
    comp = len(re.findall(rules.COMPETITOR_RE, strong)) * 3 + min(len(re.findall(rules.COMPETITOR_RE, body)), 5)
    if comp:
        out.append(f"competitor words score {comp}")
    return out


def _verdict(s: str, p, short: str, places: list[str]) -> str:
    """What the no-AI fact fallback does with one sentence."""
    from ..checker import check, rules
    n = len(s.split())
    if not 5 <= n <= 30:
        return f"dropped: {n} words"
    why = rules.why_bad_fact(s) if hasattr(rules, "why_bad_fact") else ("boilerplate" if rules.bad_fact(s) else None)
    if why:
        return f"dropped: {why}"
    if not rules.pick_facts([p.__class__(p.url, p.kind, s, [s])], places):
        return "dropped: too short or nothing concrete (number, area, business word)"
    sent = rules.ws(s).rstrip(" .")
    clause = sent if check.fact_ok(sent, short) else rules.third_person(s, short)
    if not (clause and check.fact_ok(clause, short)):
        return f"dropped: can't be turned round to start with '{short}'"
    return f"usable: '{mask(clause, 100)}'"


def fact_candidates(site, firm_name: str, places: list[str], limit: int = 8) -> list[str]:
    """Every sentence that looks like a fact, with what the no-AI fallback does with it now (and before, if
    different). Sentences about a person, and addresses, are hidden."""
    from ..checker import check, rules
    short = check.short_firm(firm_name)
    out, seen = [], set()
    for p in sorted(site.pages, key=lambda p: {"about": 0, "services": 1, "home": 2}.get(p.kind, 3)):
        for block in p.blocks:
            for s in re.split(r"(?<=[.;])\s+", block):
                s = s.strip()
                if s in seen or not (rules.FACT_WORDS.search(s) or re.search(r"\d", s)) or not 5 <= len(s.split()) <= 30:
                    continue
                seen.add(s)
                if rules.PERSON_FACT.search(s):
                    out.append(f"(a sentence about a person: hidden) -> dropped: about a person [{p.kind}]")
                elif rules.ADDRESS_FACT.search(s):
                    out.append(f"(an address: hidden) -> dropped: an address [{p.kind}]")
                else:
                    with flags(set()):
                        before = _verdict(s, p, short, places)
                    now = _verdict(s, p, short, places)
                    out.append(f"'{mask(s, 110)}' -> {now}" + (f" [before: {before}]" if before != now else "")
                               + f" [{p.kind}]")
                if len(out) >= limit:
                    return out
    return out


def describe(ctx, db, fetcher, f, key: str, places, segs) -> list[str]:
    firm = f
    from ..checker import corpname, rules, site as sitemod
    from ..checker.check import short_firm
    lines = []
    ev = db.one("SELECT data FROM events WHERE type='rejected' AND firm_id=? ORDER BY id DESC LIMIT 1", (firm["id"],))
    evd = json.loads(ev["data"]) if ev and ev["data"] else {}
    with flags(set()):
        old_site = build_site(fetcher, firm)
    new_site = build_site(fetcher, firm)
    pages = evd.get("pages") or []
    if new_site is None or not new_site.pages:
        cached = sum(fetcher.cached(u) for u in pages)
        lines.append(f"   pages: none in the crawl cache ({cached} of {len(pages)} stored page URLs cached); "
                     f"website {mask(firm['website'], 80)}")
        if key != "blocked":
            return lines
    else:
        lines.append(f"   pages read: {', '.join(p.kind for p in old_site.pages) if old_site and old_site.pages else '-'}"
                     + (f"  | with the fixes: {', '.join(p.kind for p in new_site.pages)}"
                        if [p.kind for p in new_site.pages] != [p.kind for p in (old_site.pages if old_site else [])]
                        else ""))
    if key == "blocked":
        lines.append(f"   error: {mask(firm['reject_reason'], 120)}; website {mask(firm['website'], 80)}; "
                     f"home page cached: {'yes' if new_site and new_site.pages else 'no'}")
        return lines
    if key == "pecr":
        lines.append(f"   legal/footer: {legal_line(new_site) or '-'}")
        old_nos = [n for n, *_ in old_site.company_numbers]
        new_nos = [n for n, *_ in new_site.company_numbers]
        lines.append(f"   company numbers: old pattern {', '.join(old_nos) or 'none'} | new {', '.join(new_nos) or 'none'}")
        st = ", ".join(sorted(new_site.statements)) or "none"
        lines.append(f"   society/CIO/charter/charity statements: {st}")
        lines.append(f"   postcodes on site: {', '.join(sorted(new_site.postcodes)) or 'none'}")
        with flags(set()):
            old_c = corpname.candidates(firm["name"], old_site)
        new_c = corpname.candidates(firm["name"], new_site)
        lines.append(f"   Companies House names tried: before {', '.join(repr(q) for q, _ in old_c)} | now "
                     + ", ".join(f"{q!r} ({k})" for q, k in new_c[:5]))
        evid = evd.get("corporate_evidence")
        if evid:
            lines.append(f"   corporate evidence stored: {mask(json.dumps(evid), 120)}")
        if (f["source"] or "") in corpname.REGISTER_SOURCES:
            from ..virtual_offices import is_virtual_office
            ev = f["corporate_evidence"] if "corporate_evidence" in f.keys() else None
            row = corpname._bulk_row(db, (f["company_no"] or "").upper())
            lines.append(f"   register firm: company {f['company_no'] or '-'}"
                         + (f", bulk {row['snapshot']} '{mask(row['category'], 40)}'" if row is not None else "")
                         + f", registered postcode {f['postcode'] or '-'}"
                         + (" (a virtual office: not proof)" if is_virtual_office(f["postcode"]) else "")
                         + f"; website lookup proof: {(json.loads(ev).get('proof') if ev else None) or 'not recorded'}")
            lines.append(f"   hard proof on the site now: {corpname.hard_proof(ctx, f, new_site) or 'none (name only: the name match decides)'}")
    if key == "segment":
        lines.append(f"   home title/meta/h1: '{mask(new_site.strong, 140)}'")
        sw = segment_words(new_site)
        lines.append("   segment words: " + ("; ".join(sw) if sw else "none of the target wordings"))
        with flags(set()):
            o = rules.classify(old_site.strong, old_site.scan)
        n = rules.classify(new_site.strong, new_site.scan)
        lines.append(f"   segment: before {o[0] or 'none'} (score {o[2]}, needs 2) | now {n[0] or 'none'} (score {n[2]})")
        from ..checker.site import _links
        home = fetcher.get(firm["website"] if (firm["website"] or "").startswith("http") else f"https://{firm['domain']}/")
        if home.ok:
            svc = _links(home.text, home.final_url, new_site.domains)["services"]
            lines.append(f"   'what we do' links on the home page: {', '.join(mask(u, 60) for u in svc[:4]) or 'none'}"
                         + (f" ({sum(fetcher.cached(u) for u in svc)} cached)" if svc else ""))
    if key == "area":
        lines.append(f"   postcodes: before {', '.join(sorted(old_site.postcodes)) or 'none'} | "
                     f"now {', '.join(sorted(new_site.postcodes)) or 'none'}; finder postcode {firm['postcode'] or '-'}")
        found = [p for p in places if re.search(r"\b" + re.escape(p) + r"\b", new_site.strong + " " + new_site.scan)]
        lines.append(f"   area towns/boroughs named: {', '.join(found[:6]) or 'none'}")
    if key == "fact":
        skip = db.one("SELECT data FROM events WHERE type IN ('fact_llm_skip','fact_llm_error') AND source=? "
                      "ORDER BY id DESC LIMIT 1", (short_firm(firm["name"]),))
        if skip and skip["data"]:
            d = json.loads(skip["data"])
            lines.append(f"   AI: {d.get('why') or d.get('error')}" + (f" - '{mask(d.get('fact'), 110)}'" if d.get("fact") else ""))
        else:
            lines.append("   AI: no record (AI off, or not called)")
        about_seen = any(p.kind == "about" for p in old_site.pages[:3])
        lines.append(f"   AI read: {', '.join(p.kind for p in old_site.pages[:3])} (about page {'in' if about_seen else 'NOT in'} "
                     f"the first three) | now: {', '.join(p.kind for p in sitemod.fact_pages(new_site)[:3])}")
        for c in fact_candidates(new_site, firm["name"], places) or ["no sentence with a number or business word"]:
            lines.append(f"     - {c}")
    stage, detail = evaluate(ctx, firm, new_site, places, segs)
    lines.append(f"   with the fixes: stops at '{stage}'" + (f" ({mask(detail, 90)})" if detail and stage != "form-ready" else ""))
    return lines


# ------------------------------------------------------------------ main
def _setup(a):
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    cache = Path(a.cache) if a.cache else st.cache_dir
    fetcher = CacheFetcher(cache, getattr(st, "companies_house_key", None) if a.ch else None, a.ch_max if a.ch else 0)
    tun_path = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
    tun = ro_tunables(db, tun_path)
    places = (tun.get("areas", {}).get("boroughs") or []) + (tun.get("areas", {}).get("towns") or [])
    segs = tun.get("segments") or {}
    ctx = SimpleNamespace(db=db, fetcher=fetcher, llm=SimpleNamespace(available=False),
                          settings=SimpleNamespace(companies_house_key="replay"), tunables=None)
    return db, fetcher, ctx, places, segs


def _firms(db, keys: list[str], n: int, hours: int | None):
    where = " OR ".join("reject_reason LIKE ?" for _ in keys)
    sql = (f"SELECT * FROM firms WHERE status='rejected' AND ({where})"
           + (" AND checked_at >= datetime('now', ?)" if hours else "") + " ORDER BY checked_at DESC, id DESC LIMIT ?")
    params = [REASONS[k] for k in keys] + ([f"-{int(hours)} hours"] if hours else []) + [n]
    return db.all(sql, params)


def sample(a) -> str:
    db, fetcher, ctx, places, segs = _setup(a)
    rows = _firms(db, [a.reason], a.n, a.hours)
    total = db.scalar("SELECT COUNT(*) FROM firms WHERE status='rejected' AND reject_reason LIKE ?"
                      + (" AND checked_at >= datetime('now', ?)" if a.hours else ""),
                      [REASONS[a.reason]] + ([f"-{int(a.hours)} hours"] if a.hours else []), 0)
    sub = Counter(mask(r["reject_reason"], 90) for r in db.all(
        "SELECT reject_reason FROM firms WHERE status='rejected' AND reject_reason LIKE ?"
        + (" AND checked_at >= datetime('now', ?)" if a.hours else ""),
        [REASONS[a.reason]] + ([f"-{int(a.hours)} hours"] if a.hours else [])))
    out = [f"{total} firms rejected '{a.reason}'" + (f" in the last {a.hours} h" if a.hours else "")
           + f"; showing the latest {len(rows)}. Companies House: {'on' if a.ch else 'off (--ch to look up)'}"]
    for r, c in sub.most_common(6):
        out.append(f"   {c:4}  {r}")
    stages = Counter()
    for i, f in enumerate(rows, 1):
        out.append("")
        out.append(f"#{i} {mask(f['name'], 70)}  {f['domain'] or '-'}  source={f['source'] or '-'}  "
                   f"checked {f['checked_at'] or '-'}")
        out.append(f"   reason: {mask(f['reject_reason'], 140)}")
        try:
            lines = describe(ctx, db, fetcher, f, a.reason, places, segs)
        except Exception as e:                     # one odd page must not stop the sample
            lines = [f"   (could not replay: {type(e).__name__})"]
        out += lines
        m = re.search(r"stops at '([^']+)'", " ".join(lines))
        stages[m.group(1) if m else "?"] += 1
    if rows:
        out.append("")
        out.append("With the fixes, these firms would stop at: " + ", ".join(f"{k} {v}" for k, v in stages.most_common()))
    if a.ch:
        out.append(f"Companies House look-ups used: {fetcher.ch_calls}")
    return "\n".join(out)


# ------------------------------------------------------------------ summary: what kind of firm each reject is
LOOKS = [
    ("letting / property management", re.compile(r"letting|lettings|landlords?|tenants?|to let\b|to rent\b|"
                                                 r"property management|managed propert|rent collection")),
    ("block / residential management", re.compile(r"block|leasehold|service charges?|freehold|residents?'? "
                                                  r"(?:association|management)|managing agent|\brtm\b|\brmc\b")),
    ("surveyor / fire / safety / damp", re.compile(r"surveyor|surveys?\b|fire (?:risk|safety)|asbestos|damp|eicr|"
                                                   r"health and safety|section 20")),
    ("housing / care / accommodation", re.compile(r"housing|almshouse|accommodation|hmo|co-?living|care home|"
                                                  r"short[- ]lets?|serviced apartments")),
    ("insurance / claims / restoration", re.compile(r"insur|claims|loss (?:adjust|assess)|restoration|subsidence")),
    ("developer / investor", re.compile(r"\bdevelop(?:er|ers|ment|ments)\b|invest(?:ment|ments|or|ors)\b|portfolio")),
    ("estate agent, sales", re.compile(r"estate agents?|for sale|sold stc|valuations?|buying|selling")),
]


def looks_like(site) -> str:
    from ..checker import rules
    if site is None or not site.pages:
        return "no pages in the cache"
    hay = (site.strong + " " + site.scan).lower()
    if len(site.scan) < 300:
        return "thin page (under 300 characters: JS site or placeholder)"
    comp = len(re.findall(rules.COMPETITOR_RE, hay))
    for label, rx in LOOKS:
        if len(rx.findall(hay)) >= 2:
            return label + (" (also trade words)" if comp >= 2 else "")
    if comp >= 2:
        return "builder / trade (competitor words)"
    return "other business"


def _bucket(ctx, db, f, key: str, site, places) -> str:
    from ..checker import corpname
    from ..virtual_offices import is_virtual_office
    if key == "segment":
        return looks_like(site)
    if key == "pecr":
        if site is None or not site.pages:
            return f"{f['source'] or '-'}: no pages in the cache"
        hp = corpname.hard_proof(ctx, f, site) if (f["source"] or "") in corpname.REGISTER_SOURCES else None
        if hp:
            return f"{f['source']}: {hp}"
        if site.company_numbers:
            return f"{f['source'] or '-'}: a company number on the site"
        if f["postcode"] and is_virtual_office(f["postcode"]):
            return f"{f['source'] or '-'}: registered at a virtual office, no number on the site"
        if corpname.legal_names(site.scan):
            return f"{f['source'] or '-'}: a legal name on the site, no number"
        return f"{f['source'] or '-'}: name only"
    if key == "fact":
        if site is None or not site.pages:
            return "no pages in the cache"
        verdicts = []
        for line in fact_candidates(site, f["name"], places, limit=30):
            verdicts.append(line.split(" -> ", 1)[1].split(" [")[0] if " -> " in line else "")
        if not verdicts:
            return "no sentence with a number, area or business word on the pages read"
        if any(v.startswith("usable") for v in verdicts):
            return "a usable sentence now"
        c = Counter(re.sub(r"'.*", "", v).strip() for v in verdicts)
        return "all dropped, mostly: " + c.most_common(1)[0][0].removeprefix("dropped: ")
    if key == "area":
        return "postcode found now" if site and site.postcodes else "no postcode or town on the pages read"
    return mask(f["reject_reason"], 60)


def summary(a) -> str:
    db, fetcher, ctx, places, segs = _setup(a)
    rows = _firms(db, [a.reason], a.n, a.hours)
    rank = {s: i for i, s in enumerate(STAGES)}
    buckets, recovered, ready = Counter(), Counter(), Counter()
    for f in rows:
        try:
            site = build_site(fetcher, f)
            b = _bucket(ctx, db, f, a.reason, site, places)
            stage, _ = evaluate(ctx, f, site, places, segs)
        except Exception as e:
            b, stage = f"could not replay ({type(e).__name__})", a.reason
        buckets[b] += 1
        recovered[b] += rank.get(stage, 0) > rank.get(a.reason, 0)
        ready[b] += stage == "form-ready"
    out = [f"{len(rows)} most recent '{a.reason}' rejects" + (f" in the last {a.hours} h" if a.hours else "")
           + f", by what the site looks like (crawl cache, no AI; Companies House {'on' if a.ch else 'off'}).",
           f"  {'n':>4}  {'past it now':>11}  {'form-ready':>10}  kind"]
    for b, n in buckets.most_common():
        out.append(f"  {n:4}  {recovered[b]:11}  {ready[b]:10}  {b}")
    out.append(f"  {sum(buckets.values()):4}  {sum(recovered.values()):11}  {sum(ready.values()):10}  total")
    return "\n".join(out)


def count(a) -> str:
    from ..checker import fixflags
    db, fetcher, ctx, places, segs = _setup(a)
    rows = _firms(db, list(REASONS), a.n, a.hours)
    names = list(fixflags.ON)
    rank = {s: i for i, s in enumerate(STAGES)}
    agree = cached = 0
    by_reason: dict[str, Counter] = defaultdict(Counter)
    past = Counter()
    ready = Counter()
    unknown = Counter()
    needed = Counter()        # all fixes on except this one: the firm falls back (fixes that only work together)
    svc_possible = fact_ai_quote = fact_ai_about = 0
    t0 = time.monotonic()
    for i, f in enumerate(rows, 1):
        if i % 100 == 0:
            print(f"  ... {i}/{len(rows)} ({time.monotonic() - t0:.0f} s)", file=sys.stderr)
        key = reason_key(f["reject_reason"])
        try:
            with flags(set()):
                s0 = build_site(fetcher, f)
                b_stage, _ = evaluate(ctx, f, s0, places, segs)
            if s0 is not None and s0.pages:
                cached += 1
            agree += b_stage == key or (key == "area" and b_stage == "area")
            s1 = build_site(fetcher, f)
            a_stage, _ = evaluate(ctx, f, s1, places, segs)
        except Exception:
            by_reason[key]["could not replay"] += 1
            continue
        by_reason[key][a_stage] += 1
        if key == "segment" and s0 is not None and s0.pages:
            from ..checker.site import _links
            home = fetcher.get(f["website"] if (f["website"] or "").startswith("http") else f"https://{f['domain']}/")
            if home.ok and _links(home.text, home.final_url, s0.domains)["services"] and not any(
                    p.kind == "services" for p in s1.pages):
                svc_possible += 1
        if key == "fact":
            from ..checker.check import short_firm
            sk = db.one("SELECT data FROM events WHERE type='fact_llm_skip' AND source=? ORDER BY id DESC LIMIT 1",
                        (short_firm(f["name"]),))
            if sk and "quote not found" in (sk["data"] or ""):
                fact_ai_quote += 1
            if s0 is not None and s0.pages and not any(p.kind == "about" for p in s0.pages[:3]) and any(
                    p.kind == "about" for p in s0.pages):
                fact_ai_about += 1
        if rank.get(a_stage, 0) <= rank.get(b_stage, 0):
            continue
        if a_stage == "corporate (needs Companies House)":
            unknown["all fixes"] += 1
        past["all fixes"] += 1
        ready["all fixes"] += a_stage == "form-ready"
        for fx in names:                                       # which fix does it on its own?
            with flags({fx}):
                sx = build_site(fetcher, f)
                x_stage, _ = evaluate(ctx, f, sx, places, segs)
            if rank.get(x_stage, 0) > rank.get(b_stage, 0):
                past[fx] += 1
                ready[fx] += x_stage == "form-ready"
                unknown[fx] += x_stage == "corporate (needs Companies House)"
            with flags(set(names) - {fx}):                     # ... and which ones it can't do without
                sy = build_site(fetcher, f)
                y_stage, _ = evaluate(ctx, f, sy, places, segs)
            needed[fx] += rank.get(y_stage, 0) < rank.get(a_stage, 0)
    out = [f"Replayed {len(rows)} most recent rejects (pecr/segment/fact/area/blocked) from the crawl cache: "
           f"no web requests, no AI, Companies House {'on (' + str(fetcher.ch_calls) + ' look-ups)' if a.ch else 'off'}.",
           f"  home page cached for {cached}; replay without the fixes gives the stored reason for {agree} "
           f"(the rest: page no longer cached, AI-dependent segment/fact, or Companies House needed)."]
    out.append("")
    out.append("Where they stop WITH all fixes, by stored reason:")
    for k in REASONS:
        c = by_reason.get(k)
        if c:
            out.append(f"  {k:8} {sum(c.values()):4}: " + ", ".join(f"{s} {n}" for s, n in c.most_common()))
    out.append("")
    out.append("Per fix: rejects that get past their old stop with this fix alone / of those, form-ready / needed "
               "(all other fixes on, this one off: the firm drops back)"
               + ("" if a.ch else " / stop at the corporate check for want of Companies House (run with --ch)") + ":")
    for fx in names + ["all fixes"]:
        out.append(f"  {fx:17} {past[fx]:4} / {ready[fx]:4} / " + (f"{needed[fx]:4}" if fx != "all fixes" else "   -")
                   + ("" if a.ch else f" / {unknown[fx]:4}"))
    out.append("")
    out.append("Not countable from stored data (needs a live re-check):")
    out.append(f"  services_page: {svc_possible} segment rejects link to a 'what we do' page that was never fetched")
    out.append(f"  fact_quote (AI): {fact_ai_quote} fact rejects where the AI's quote 'was not found on the site'")
    out.append(f"  fact_pages (AI): {fact_ai_about} fact rejects where the AI never saw the about page we had read")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.reject_sample",
                                 description="Read-only: what the checker saw on rejected firms; what the fixes recover.")
    ap.add_argument("--reason", choices=list(REASONS), help="which rejects to sample")
    ap.add_argument("--n", type=int, default=None, help="how many (default 25 for a sample, 1000 for --count)")
    ap.add_argument("--hours", type=int, default=None, help="only rejects checked in the last N hours")
    ap.add_argument("--count", action="store_true", help="replay the last N rejects with and without each fix")
    ap.add_argument("--summary", action="store_true", help="with --reason: counts by kind of firm, no per-firm detail")
    ap.add_argument("--ch", action="store_true", help="allow read-only Companies House look-ups")
    ap.add_argument("--ch-max", type=int, default=600, help="at most this many Companies House look-ups (default 600)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    ap.add_argument("--cache", help="crawl cache directory (default: the bot's)")
    a = ap.parse_args(argv)
    if not a.count and not a.reason:
        ap.error("give --reason or --count")
    if a.n is None:
        a.n = 1000 if a.count else 25
    print(count(a) if a.count else summary(a) if a.summary else sample(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
