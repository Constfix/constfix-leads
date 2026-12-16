"""Never a director's email (Ray's rule; lead 16 Dec 18:00, before the 17 Dec emails).

A named address at a company (michael@michaelanthony.co.uk, john@fortisblock.co.uk, levent.cakir@...) is not used for
cold email when the name is one of the company's Companies House OFFICERS (director, secretary, LLP member ...):
  - first name + surname in the address (john.smith@, j.smith@, jsmith@, smith.john@): an officer, current or
    resigned, with that surname and a matching first name / initial;
  - first name only (michael@, chris@): a CURRENT officer with that first name (chris = Christopher too), or the
    firm's name / domain contains it ('Michael Anthony Lettings', michaelanthony.co.uk);
  - a surname alone (smith@): an officer with that surname.
Officer names come from kv 'officers:<company number>' (kept OFFICER_DAYS), else ONE Companies House officers call
inside the finder's day allowance (take_ch_unit: 5% of finder.ch_requests_per_day, at most OFFICER_LOOKUPS_PER_DAY,
counted with discovery's own calls). Fail closed: no company number, no Companies House key, a failed or refused lookup,
or a day's allowance used up -> the named address is treated as a director's. The email lane then takes the firm's
general address (info@ / office@ / enquiries@ ...) if one passes the address rules, else the firm is held.
Role / department / branch / place addresses (info@, lettings@, islington@) are never names and are not checked.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone

OFFICER_DAYS = 30
OFFICER_LOOKUPS_PER_DAY = 400
_FAILED: dict[str, float] = {}          # company number -> time of a failed lookup (no retry for 10 minutes)
_FAIL_GAP_S = 600
NAME_TOKEN = re.compile(r"^[a-z]{2,30}$")


def _tokens(email: str) -> list[str]:
    local = (email or "").split("@")[0].lower()
    return [t for t in re.split(r"[._+\-]", local) if t]


def person_tokens(email: str, places=()) -> list[str]:
    """The name-like parts of an address's local part ([] = a role / department / branch / place / number address)."""
    from .rules import EXACT_ROLE_LOCAL, FORENAMES, ROLE_ONLY, SURNAMES, not_a_person
    toks = _tokens(email)
    if not toks or any(not NAME_TOKEN.match(t) and not re.fullmatch(r"[a-z]", t) for t in toks):
        return []                                    # digits / odd characters: not a plain name
    if len(toks) == 1 and toks[0] in EXACT_ROLE_LOCAL:
        return []                                    # cs@ / hi@ as the whole mailbox: a role (REVIEW1 N1)
    if len(toks) >= 2:
        # REVIEW1 S2: an initial + a word or a word + a word (j.hayes@, s.walton@, sarah.sutton@) is a person whatever
        # the words are as places - only parts that are all role / department words (lettings.team@) are not
        if all(t in ROLE_ONLY for t in toks):
            return []
        return toks
    # B6 (R3 round 5 ALERT): a word that is a place AND a common first name (victoria@, chelsea@, hope@) is checked
    # like a name - victoria@ may be a director's own address
    if all(not_a_person(t, places) and t not in FORENAMES and t not in SURNAMES for t in toks if len(t) > 1):
        return []
    return toks


def parse_officer(name: str) -> tuple[str, list[str]] | None:
    """'SMITH, John Michael' -> ('smith', ['john', 'michael']); a corporate officer (no comma) -> None."""
    if not name or "," not in name:
        return None
    sur, _, fore = name.partition(",")
    sur = re.sub(r"[^a-z]", "", sur.lower())
    fore = [re.sub(r"[^a-z]", "", f.lower()) for f in fore.split()]
    fore = [f for f in fore if f and f not in ("mr", "mrs", "ms", "miss", "dr", "sir")]
    return (sur, fore) if sur else None


def _first_ok(token: str, forename: str) -> bool:
    """'chris' ~ 'christopher', 'jon' ~ 'jonathan', 'j' ~ 'john' (an initial)."""
    if not token or not forename:
        return False
    if len(token) == 1:
        return forename[0] == token
    return token == forename or (len(token) >= 3 and forename.startswith(token)) or \
        (len(forename) >= 3 and token.startswith(forename))


def matches_officer(toks: list[str], officers: list[dict]) -> dict | None:
    """The officer the address names, or None. officers: [{'name', 'role', 'resigned'}] as Companies House lists them."""
    people = []
    for o in officers:
        p = parse_officer(o.get("name") or "")
        if p and not str(o.get("role") or "").startswith("corporate"):
            people.append((p[0], p[1], o))
    for sur, fore, o in people:
        active = not o.get("resigned")
        if len(toks) >= 2:
            # first + surname in either order, or an initial with the surname (j.smith / smith.j)
            for a, b in ((toks[0], toks[-1]), (toks[-1], toks[0])):
                if b == sur and any(_first_ok(a, f) for f in fore[:2]):
                    return o
        else:
            t = toks[0]
            if t == sur:
                return o                                        # smith@
            if len(t) > 3 and t[1:] == sur and fore and fore[0][0] == t[0]:
                return o                                        # jsmith@
            if len(t) > 3 and fore and t.startswith(fore[0]) and t[len(fore[0]):] == sur:
                return o                                        # johnsmith@
            if active and fore and _first_ok(t, fore[0]) and len(t) > 1:
                return o                                        # michael@ / chris@: a current officer's first name
    return None


OFFICER_SHARE = 0.05                    # of the day's Companies House allowance (finder.ch_requests_per_day, 8,000)


def take_ch_unit(ctx) -> bool:
    """One Companies House call for an officer look-up, inside the finder's day allowance (lead 16 Dec: officer
    look-ups must never starve discovery): at most OFFICER_SHARE of finder.ch_requests_per_day (and never more than
    OFFICER_LOOKUPS_PER_DAY), and only while the day's total allowance has room. The call is counted where the finder
    counts (finder_used:ch_requests:<day>, consumer 'officers'), so discovery sees it. False = no call (fail closed);
    also when the count can't be written (a read-only diag report never calls)."""
    db = ctx.db
    day = ctx.now().date()
    try:
        daily = int((ctx.tunables.get("finder", default={}) or {}).get("ch_requests_per_day", 2500) or 2500)
    except (TypeError, ValueError, AttributeError):
        daily = 2500
    share = max(0, min(OFFICER_LOOKUPS_PER_DAY, int(daily * OFFICER_SHARE)))
    total_key, mine_key = f"finder_used:ch_requests:{day}", f"finder_used:ch_requests:officers:{day}"
    try:
        total, mine = int(db.kv_get(total_key, "0") or 0), int(db.kv_get(mine_key, "0") or 0)
    except (TypeError, ValueError):
        return False
    if mine >= share or total >= daily:
        return False
    try:
        db.kv_set(mine_key, str(mine + 1))
        db.kv_set(total_key, str(total + 1))
        db.kv_set(f"officer_lookups:{day.isoformat()}", str(mine + 1))
    except Exception:                                    # noqa: BLE001 - a read-only database: no count, no call
        return False
    return True


def _cached(db, no: str) -> list[dict] | None:
    raw = db.kv_get(f"officers:{no}")
    if not raw:
        return None
    try:
        c = json.loads(raw)
        if datetime.fromisoformat(c["at"]) > datetime.now(timezone.utc) - timedelta(days=OFFICER_DAYS):
            return c["items"]
    except (ValueError, KeyError, TypeError):
        pass
    return None


def officers(ctx, company_no: str | None, lookup: bool = True) -> list[dict] | None:
    """The company's officers (cached), or None when they can't be known now (no number, no key, the allowance used,
    a failed call) - the caller fails closed."""
    from ..finder.store import norm_company_no
    no = norm_company_no(company_no)
    if not no:
        return None
    db = ctx.db
    hit = _cached(db, no)
    if hit is not None or not lookup:
        return hit
    if not getattr(ctx.settings, "companies_house_key", None):
        return None
    if time.time() - _FAILED.get(no, 0) < _FAIL_GAP_S:
        return None
    if not take_ch_unit(ctx):
        return None
    from .apis import _ch_get
    try:
        d = _ch_get(ctx, f"/company/{no}/officers", {"items_per_page": 100})
    except Exception:                                    # noqa: BLE001 - any failure: fail closed, retry later
        _FAILED[no] = time.time()
        return None
    if d is None:                                        # 404: no such company - nothing to compare with
        _FAILED[no] = time.time()
        return None
    items = [{"name": str(i.get("name") or ""), "role": str(i.get("officer_role") or ""),
              "resigned": bool(i.get("resigned_on"))} for i in (d.get("items") or [])]
    try:
        db.kv_set(f"officers:{no}", json.dumps({"at": datetime.now(timezone.utc).isoformat(), "items": items}))
    except Exception:                                    # noqa: BLE001
        pass
    return items


def _name_in_firm(toks: list[str], firm) -> bool:
    """The firm's own name or website domain contains the person's name ('Michael Anthony', michaelanthony.co.uk)."""
    from ..db import norm_domain
    from .rules import GENERIC_LOCAL
    get = (lambda k: firm[k] if k in firm.keys() else None) if hasattr(firm, "keys") else (lambda k: None)
    name = re.sub(r"[^a-z]", "", str(get("name") or "").lower())
    dom = (norm_domain(get("domain") or "") or "").split(".")[0].replace("-", "")
    words = set(re.findall(r"[a-z]+", str(get("name") or "").lower()))
    for t in toks:
        if len(t) < 3 or t in GENERIC_LOCAL:
            continue
        if t in words or (len(t) >= 4 and (t in name or t in dom)):
            return True
    return False


def director_hold(ctx, c, firm, lookup: bool = True, places=()) -> str | None:
    """Why this named address must not get a cold email (Ray: never directors' emails), or None. Fail closed."""
    email = str((c["email"] if hasattr(c, "keys") else c.get("email")) or "").lower()
    toks = person_tokens(email, places)
    if not toks:
        return None
    if firm is None:
        return "a named address - its firm can't be read (treated as a director's)"
    if _name_in_firm(toks, firm):
        return "a named address whose name is in the firm's own name / domain (treated as a director's)"
    no = firm["company_no"] if "company_no" in firm.keys() else None
    offs = officers(ctx, no, lookup=lookup)
    if offs is None:
        return ("a named address - the company's officers can't be checked now (treated as a director's; "
                "Companies House look-up missing / failed / day's allowance used)")
    o = matches_officer(toks, offs)
    if o:
        role = (o.get("role") or "officer").replace("-", " ")
        return f"a named address of a Companies House officer ({role}{', resigned' if o.get('resigned') else ''})"
    return None


def warm(ctx, limit: int = 300) -> dict:
    """Before the email window (job hygiene, 02:30): look up the officers of email-lane firms whose sendable-looking
    addresses include a named one and whose officers aren't cached - so the 08:00 send run reads the cache and does
    not wait on Companies House. Within the day's allowance; read-only towards the firms."""
    from .rules import place_names
    places = place_names(ctx)
    rows = ctx.db.all("SELECT f.id, f.company_no, c.email FROM firms f JOIN contacts c ON c.firm_id=f.id "
                      "WHERE f.status IN ('verified','contacted') AND f.channel='email' AND c.dead=0 "
                      "AND COALESCE(c.verify_status,'') NOT IN ('bad','invalid') AND f.company_no IS NOT NULL "
                      "ORDER BY f.id")
    # B6 (16 Dec): in SEND ORDER - the email lane's own queue (sender.candidates: today's first 20, then the next...)
    # first, every other email firm after it by id - so the allowance is spent on the firms the 08:00 run reaches
    try:
        from ..outreach_mail.sender import candidates
        pos = {fid: i for i, (fid, _kind) in enumerate(candidates(ctx, 3000))}
    except Exception:                                    # noqa: BLE001 - the old order if the queue can't be read
        pos = {}
    rows = sorted(rows, key=lambda r: (pos.get(r["id"], len(pos)), r["id"]))
    seen: set[str] = set()
    out = {"looked_up": 0, "cached": 0, "unknown": 0}
    for r in rows:
        no = r["company_no"]
        if no in seen or not person_tokens(r["email"], places):
            continue
        seen.add(no)
        if officers(ctx, no, lookup=False) is not None:
            out["cached"] += 1
            continue
        if out["looked_up"] + out["unknown"] >= limit:
            break
        got = officers(ctx, no, lookup=True)
        out["looked_up" if got is not None else "unknown"] += 1
    if out["looked_up"] or out["unknown"]:
        ctx.db.log_event("officers_warmed", source="checker", data=out)
    return out
