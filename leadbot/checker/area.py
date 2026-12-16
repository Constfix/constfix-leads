"""Area check: London and the towns within about an hour of it (ENH1, 16 Dec; BACKLOG 'area unknown' 39 / 'outside
area' 68 in 2 days).

Live sample (diag 20261216-enh1-h, 9 days: 95 'outside area', 71 'area unknown'):
  - 'outside area' is almost always right: Southampton / Leeds / Newcastle / Birmingham block managers, Water
    Hygiene firms in Oxfordshire... A few national firms show an out-of-area head office AND a London landline or
    London places (Rent My Home LE1 + 020, Easy Housing Association B19 + 020) - their London address, if any, is
    on a page we didn't read.
  - 'area unknown' is often wrong: Ray's own past form firms in London with no postcode on the pages read but a
    London landline (Shepherds Bush Housing Group, Blackheath Properties Management 020 8859, Aspect Property
    Management 020 7828, MX Lettings 020 7205, Manage My Block 020 3195, Scott Chartered Surveyors 020 7175 ...)
    or a nearby one (Reids Property 01689 Orpington, Brookwood Lettings 01932 Weybridge, Oakmont 01708 Romford).

What changed (honest misses only; the area list, the closeness per postcode area and the threshold are as before):
  1. postcodes the wider reading finds on the pages already read (any case / odd spacing, schema.org PostalAddress,
     map embeds, data-*address attributes: site.pc_more) count like the others;
  2. a firm with no in-area postcode but an in-area sign (a borough / town of ours named on its pages, or a London /
     nearby landline) gets ONE more page of its own site read (a 'find us' / offices / branches / contact / about
     link, polite fetcher): a postcode there counts - a London branch of an out-of-area firm is found this way;
  3. still no postcode anywhere on the site: a borough / town of ours named on its pages (as before), or else a
     London / nearby geographic landline on its pages, places it - at most 0.8, like a place name. The registered
     office alone (an accountant's address) no longer outweighs the site's own place names / landline when the site
     shows no postcode of its own. Mobile (07) and non-geographic (03 / 08) numbers say nothing.
A site whose own postcodes are all outside, with no in-area postcode on the one more page, stays outside.
Switch: fixflags.ON['area_more'].
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from types import SimpleNamespace

from . import fixflags, rules

OUTSIDE = "outside area (London and the towns within about an hour of it)"
UNKNOWN = "area unknown"
PHONE_MAX = 0.8                 # a landline is a sign, not an address: never more than a place name

# Geographic dialling codes -> the postcode area they serve (closeness then as rules.postcode_closeness).
PHONE_AREAS = {
    "4420": "E",
    "441708": "RM", "441689": "BR", "441895": "UB", "441322": "DA", "441474": "DA", "441375": "RM", "441959": "TN",
    "441883": "RH", "441727": "AL", "441707": "AL", "441923": "WD", "441582": "LU", "441525": "LU", "441438": "SG",
    "441462": "SG", "441763": "SG", "441767": "SG", "441920": "SG", "441992": "SG", "441442": "HP", "441494": "HP",
    "441296": "HP", "441279": "CM", "441245": "CM", "441277": "CM", "441621": "CM", "441376": "CM", "441371": "CM",
    "441268": "SS", "441702": "SS", "441622": "ME", "441634": "ME", "441795": "ME", "441892": "TN", "441732": "TN",
    "441580": "TN", "441424": "TN", "441293": "RH", "441737": "RH", "441306": "RH", "441342": "RH", "441403": "RH",
    "441444": "RH", "441483": "GU", "441276": "GU", "441252": "GU", "441428": "GU", "44118": "RG", "441344": "RG",
    "441628": "SL", "441753": "SL", "441372": "KT", "441932": "KT", "441784": "TW", "441273": "BN", "441903": "BN",
    "441908": "MK", "441234": "MK", "441227": "CT", "441843": "CT", "441206": "CO",
}


# BUG1 16 Dec (live, diag 20261216-bug1-ar3: 45 'area unknown' in 3 days, e.g. Thrale Almshouses in Streatham,
# Shepherds Bush Housing Group): our place list has the 33 boroughs by their official names ('Kensington and Chelsea',
# 'Richmond upon Thames') and 44 towns, so a site that only says 'Streatham', 'Shepherd's Bush', 'Fulham' or
# 'Canary Wharf' named no place of ours. These London districts count like a borough name - only when the site shows
# no postcode of its own (a far-away firm shows its own postcode and stays out). Names used elsewhere in the UK or
# for other things (Richmond, Kingston, Stratford, Chelsea, Wimbledon, Hayes ...) are left out on purpose.
LONDON_DISTRICTS = [
    "Shepherd's Bush", "Shepherds Bush", "Streatham", "Clapham", "Brixton", "Peckham", "Dulwich", "Camberwell",
    "Bermondsey", "Rotherhithe", "Deptford", "New Cross", "Catford", "Forest Hill", "Sydenham", "Crystal Palace",
    "West Norwood", "Herne Hill", "Battersea", "Balham", "Tooting", "Earlsfield", "Putney", "Fulham", "Mayfair",
    "Marylebone", "Belgravia", "Pimlico", "Knightsbridge", "Notting Hill", "Holland Park", "South Kensington",
    "Earl's Court", "Earls Court", "Bayswater", "Paddington", "Maida Vale", "St John's Wood", "Hampstead",
    "Highgate", "Holloway", "Camden Town", "Kentish Town", "Bloomsbury", "Holborn", "Clerkenwell", "Shoreditch",
    "Hoxton", "Dalston", "Stoke Newington", "Bethnal Green", "Mile End", "Whitechapel", "Canary Wharf",
    "Isle of Dogs", "Walthamstow", "Leytonstone", "Wanstead", "Kilburn", "Willesden", "Harlesden", "Chiswick",
    "Hammersmith", "Southall", "Twickenham", "Teddington", "Surbiton", "Tottenham", "Wood Green", "Muswell Hill",
    "Crouch End", "Finchley", "Golders Green", "Hendon", "Edgware", "Stanmore", "Pinner", "Ruislip", "Uxbridge",
    "Wembley", "Ilford", "Romford", "Hornchurch", "Upminster", "Edmonton", "Southgate", "Bexleyheath", "Eltham",
    "Woolwich", "Thamesmead", "Orpington", "Beckenham", "Chislehurst", "Sidcup", "Mitcham", "Morden",
    "Thornton Heath", "Purley", "Coulsdon", "Carshalton", "Wallington", "Kingston upon Thames", "Richmond upon Thames",
    "Isleworth", "Feltham", "Brentford", "Acton", "Greenford", "Northolt", "Hackney Wick", "Docklands",
]


def enabled() -> bool:
    return bool(fixflags.ON.get("area_more", True))


def districts_on() -> bool:
    return bool(fixflags.ON.get("area_districts", True))


def phone_closeness(phones) -> tuple[float, str | None]:
    """Best closeness from the site's own geographic landlines ('44208...' style), capped at PHONE_MAX."""
    best: tuple[float, str | None] = (0.0, None)
    for p in phones or ():
        p = str(p)
        code = next((c for c in sorted(PHONE_AREAS, key=len, reverse=True) if p.startswith(c)), None)
        if code:
            c = min(PHONE_MAX, rules.postcode_closeness(PHONE_AREAS[code] + "1"))
            if c > best[0]:
                best = (c, p)
    return best


def script_area(site, places) -> tuple[float, str] | None:
    """LEAD3 16 Dec: a postcode of ours that the site keeps only in its own inline scripts (Wix / Squarespace footers
    are drawn from them) places a site that shows no postcode of its own - at most PHONE_MAX, like a place name.
    Only ever towards 'in our area': a far postcode in a script (a widget maker's address) says nothing."""
    if not script_on():
        return None
    pcs = [p for p in (getattr(site, "pc_script", None) or {}) if p.upper() not in rules.IGNORE_POSTCODES]
    best = max(((rules.postcode_closeness(p), p) for p in pcs), default=(0.0, None))
    return (min(PHONE_MAX, best[0]), best[1]) if best[0] > 0 else None


def script_on() -> bool:
    return bool(fixflags.ON.get("area_script_pc", True))


@dataclass
class Area:
    closeness: float
    best_pc: str | None
    place: str | None
    how: str
    postcodes: list
    more: dict | None = None

    @property
    def reject(self) -> str:
        return OUTSIDE if self.postcodes else UNKNOWN


def decide(ctx, firm, site, places, fetcher=None) -> Area:
    """The checker's area decision for one firm (see the module doc)."""
    text = (site.strong or "") + " " + (site.scan or "")
    ro = [firm["postcode"]] if firm["postcode"] else []
    own = list(site.postcodes)
    if not enabled():
        c, pc, place = rules.best_area(own + ro, places, text)
        return Area(c, pc, place, "postcode" if pc else "place" if c else "none", own + ro)
    own += [p for p in (getattr(site, "pc_more", None) or {}) if p not in own]
    if districts_on():
        places = list(places) + [d for d in LONDON_DISTRICTS if d not in places]
    c, pc, place = rules.best_area(own + ro, places, text)
    if c > 0:
        return Area(c, pc, place, "postcode" if pc else "place named on the site", own + ro)
    own_real = [p for p in own if p.upper() not in rules.IGNORE_POSTCODES]
    ph_c, ph = phone_closeness(getattr(site, "phones", None))
    more = None
    # an in-area sign - or (BUG1) no postcode of its own at all: one more page of its own site may show the address;
    # a postcode there decides as usual (a far one makes the firm 'outside', never 'in')
    if place or ph_c > 0 or (not own_real and districts_on()):
        f = fetcher or getattr(ctx, "fetcher", None)
        if f is not None:
            from .site import fetch_more
            page, pcs, url = fetch_more(f, site)
            if url:
                more = {"url": url, "read": page is not None, "postcodes": pcs[:5]}
            if pcs:
                c2, pc2, _ = rules.best_area(pcs, places, "")
                if c2 > 0:
                    return Area(c2, pc2, place, f"postcode on {url}", own + ro + pcs, more)
    if not own_real:                         # the site itself shows no postcode: its own signs decide
        sc = script_area(site, places) if not (more or {}).get("postcodes") else None
        if sc:
            return Area(sc[0], sc[1], place, f"postcode {sc[1]} in the page source", own + ro, more)
        if place:
            return Area(0.8, None, place, f"'{place}' named on the site" + (" (registered office elsewhere)" if ro
                                                                              else ""), own + ro, more)
        if ph_c > 0:
            return Area(ph_c, None, None, f"landline {ph}", own + ro, more)
    return Area(0.0, None, place, "none", own + ro + ((more or {}).get("postcodes") or []), more)


# ---------------------------------------------------------------- one-off re-run (9 days before the release)
SWEEP_VERSION = "4"         # LEAD3 16 Dec: place names however written (v3) + script-only postcodes (v4)
SWEEP_DAYS = 14
SWEEP_PER_RUN = 60


def candidates(ctx, start: str | None = None, days: int = SWEEP_DAYS, skip_done: bool = True) -> list:
    rows = ctx.db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason IN (?, ?) AND checked_at >= "
                      "datetime(COALESCE(?, 'now'), ?) AND checked_at <= COALESCE(?, datetime('now')) "
                      "ORDER BY checked_at DESC, id DESC", (OUTSIDE, UNKNOWN, start, f"-{int(days)} days", start))
    pre = f"area{SWEEP_VERSION}:"
    done = {r["key"] for r in ctx.db.all("SELECT key FROM kv WHERE key LIKE ?", (pre + "%",))} if skip_done else set()
    return [r for r in rows if f"{pre}{r['id']}" not in done]


def _places(ctx) -> list:
    t = getattr(ctx, "tunables", None)
    if not t:
        return []
    return (t.get("areas", "boroughs", default=[]) or []) + (t.get("areas", "towns", default=[]) or [])


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch: past area rejects now placed in our area go back to the checker, once each."""
    if not enabled():
        return None
    db = ctx.db
    done_key, start_key = f"area_sweep_done:{SWEEP_VERSION}", f"area_sweep_start:{SWEEP_VERSION}"
    if apply and db.kv_get(done_key):
        return None
    start = db.kv_get(start_key)
    if apply and not start:
        start = db.scalar("SELECT datetime('now')")
        db.kv_set(start_key, start)
    rows = candidates(ctx, start)[:limit]
    if apply and not rows:
        db.kv_set(done_key, db.scalar("SELECT datetime('now')"))
        return None
    from .site import crawl
    places = _places(ctx)
    out = {"looked": 0, "in_area": 0, "requeued": 0, "sample": []}
    for f in rows:
        out["looked"] += 1
        try:
            site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
            a = decide(ctx, f, site, places) if site.pages else None
        except Exception:                     # noqa: BLE001 - one odd site never stops the batch
            a = None
        ok = bool(a and a.closeness > 0)
        if apply:
            db.kv_set(f"area{SWEEP_VERSION}:{f['id']}", a.how[:80] if ok else "no")
        if not ok:
            continue
        out["in_area"] += 1
        if len(out["sample"]) < 10:
            out["sample"].append(f"{f['name']} ({f['domain']}): {a.how}")
        if apply:
            cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND "
                             "status='rejected' AND reject_reason=?", (f["id"], f["reject_reason"]))
            if cur.rowcount:
                out["requeued"] += 1
                db.log_event("area_requeued", f["id"], "checker", {"how": a.how, "was": f["reject_reason"]})
    if apply and out["looked"]:
        db.log_event("area_sweep", source="checker", data={k: v for k, v in out.items() if k != "sample"})
    return out


def report(a) -> str:
    """Read-only: the last N days of area rejects decided again from the crawl cache (no AI; with --fetch-extra the one
    more page is read politely into a throw-away cache; database read-only)."""
    from collections import Counter
    from types import SimpleNamespace
    from ..tools.reject_sample import _setup, build_site, mask
    from .namepostcode import _CacheThenPolite
    a.ch, a.ch_max = False, 0
    db, fetcher, ctx, places, _segs = _setup(a)
    more_fetcher = _CacheThenPolite(fetcher) if getattr(a, "fetch_extra", False) else fetcher
    rows = candidates(ctx, None, days=a.days, skip_done=False)
    c, back = Counter(), []
    for f in rows:
        kind = "outside area" if f["reject_reason"] == OUTSIDE else "area unknown"
        c[f"{kind}: looked at"] += 1
        site = build_site(fetcher, f)
        if site is None or not site.pages:
            c[f"{kind}: no pages in the crawl cache"] += 1
            continue
        ar = decide(SimpleNamespace(fetcher=more_fetcher), f, site, places, fetcher=more_fetcher)
        if ar.closeness > 0:
            how = ar.how.split(" ")[0] if ar.how.startswith("landline") else ar.how.split(" on ")[0].split("'")[0]
            c[f"{kind}: NOW IN AREA ({how.strip() or 'place'})"] += 1
            back.append((f, ar, kind))
    out = [f"Area rejects in the last {a.days} days decided again (crawl cache"
           + (f"; {more_fetcher.fetched} pages read politely" if more_fetcher is not fetcher else
              "; one more page only if cached - add --fetch-extra") + "). Back in area still have to pass PECR, "
           "still-alive and the form checks.", ""]
    out += [f"  {n:4}  {k}" for k, n in sorted(c.items())]
    out += ["", f"Back in area (up to {a.examples}):"]
    for i, (f, ar, kind) in enumerate(back[: a.examples], 1):
        out.append(f"  {i:2}. {mask(f['name'], 50)}  {f['domain']}  ({kind}, source {f['source'] or '-'}, firm "
                   f"{f['id']}): {mask(ar.how, 90)}, closeness {ar.closeness}")
    return "\n".join(out)


def misses(a) -> str:
    """Read-only (LEAD3 16 Dec): for each area reject still not placed, the signs a person would use - so the next
    honest extraction miss can be sized from live data before anything changes: a postcode of ours only inside the
    page's scripts (a site built in Wix / Squarespace and the like draws its footer from them), a London postcode
    district written alone ('London W12'), a London / nearby landline. Nothing here places a firm; crawl cache only,
    no web requests, database read-only. Names masked, no phone numbers or emails printed."""
    import re
    from collections import Counter
    from ..tools.reject_sample import _setup, build_site, mask
    from .site import LOOSE_PC_RE
    a.ch, a.ch_max = False, 0
    db, fetcher, ctx, places, _segs = _setup(a)
    places = list(places) + [d for d in LONDON_DISTRICTS if d not in places]
    outward = re.compile(r"\bLondon,?[\s\u00a0]+((?:EC|WC|NW|SE|SW|E|N|W)[0-9]{1,2}[A-Z]?)(?![A-Za-z0-9])")
    c, lines = Counter(), []
    for f in candidates(ctx, None, days=a.days, skip_done=False):
        kind = "outside area" if f["reject_reason"] == OUTSIDE else "area unknown"
        site = build_site(fetcher, f)
        if site is None or not site.pages:
            c[f"{kind}: no pages in the crawl cache"] += 1
            continue
        c[f"{kind}: looked at"] += 1
        ar = decide(SimpleNamespace(fetcher=fetcher), f, site, places, fetcher=fetcher)
        if ar.closeness > 0:
            c[f"{kind}: in area now ({ar.how.split(' ')[0]})"] += 1
            continue
        own = {p.upper() for p in list(site.postcodes) + list(getattr(site, "pc_more", {}) or {})}
        script_pcs = []
        for pg in site.pages:
            r = fetcher.get(pg.url)
            for m in LOOSE_PC_RE.finditer(getattr(r, "text", "") or ""):
                pc = f"{m.group(1).upper()} {m.group(2).upper()}"
                if pc not in own and pc not in script_pcs:
                    script_pcs.append(pc)
        ours = [p for p in script_pcs if rules.postcode_closeness(p) > 0]
        text = (site.strong or "") + " " + (site.scan or "")
        outs = sorted({m.group(1) for m in outward.finditer(text)})
        ph_c, _ph = phone_closeness(getattr(site, "phones", None))
        signs = []
        if ours:
            signs.append("postcode of ours only in the page source: " + ", ".join(p.split()[0] for p in ours[:3]))
        if outs:
            signs.append("London postcode district written alone: " + ", ".join(outs[:3]))
        if ph_c:
            signs.append("London / nearby landline")
        own_areas = sorted({p.split()[0] for p in own})[:4]
        for sgn in signs:
            c[f"{kind}: {sgn.split(':')[0]}"] += 1
        if not signs:
            c[f"{kind}: no sign of ours found"] += 1
        elif len(lines) < a.examples:
            lines.append(f"  {mask(f['name'], 50)}  {f['domain']}  ({kind}, source {f['source'] or '-'}, firm {f['id']};"
                         f" own postcode districts {', '.join(own_areas) or 'none'}): " + "; ".join(signs))
    out = [f"Area rejects in the last {a.days} days still not placed: signs of ours the area check does not use "
           "(crawl cache only, read-only; nothing here places a firm).", ""]
    out += [f"  {n:4}  {k}" for k, n in sorted(c.items())]
    out += ["", f"Examples (up to {a.examples}):"] + (lines or ["  none"])
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.area",
                                 description="Read-only: past area rejects decided again (crawl cache, no AI).")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--days", type=int, default=SWEEP_DAYS)
    ap.add_argument("--examples", type=int, default=10)
    ap.add_argument("--fetch-extra", action="store_true", help="read the one more page politely when not cached")
    ap.add_argument("--misses", action="store_true", help="with --report: signs of ours the area check doesn't use")
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    print(misses(a) if a.misses else report(a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
