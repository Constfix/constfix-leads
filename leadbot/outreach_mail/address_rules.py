"""Cold email only to addresses that will arrive (ENH2, 16 Dec; coordinator: "make bounces rare BEFORE sending,
honestly"). sales@ sent 31 cold emails on 15 Dec and 3 hard-bounced; Ray's locked rule stops cold email for a week
above 3% bounces in 7 days.

The 3 bounces (diag 20261216-enh2-d): all three addresses were read from the firm's own home page on 15 Dec a minute
before sending, MX fine, no paid checker (free mode):
  - 2300enquiries@newagelettings.co.uk (5.1.10): phone digits glued to the address; it passed because it sat in a
    mailto link (rules.email_problem allows a digit-led local part there) and the nightly glued-address sweep had not
    run yet -> rule 1 holds it, mailto or not;
  - stroudgreen@hobartsproperty.co.uk (5.4.1): their Microsoft 365 rejects unknown recipients for the whole domain ->
    after a 5.4.1 the domain is not cold-emailed again (rule 7);
  - info@sajiproperty.com (5.1.1): looked fine on every honest signal; nothing short of SMTP probing (never done)
    would have caught it.

Rules (switch: limits email.address_rules.enabled; all pre-send, nothing sent to their servers, NO SMTP probing):
  static (contact_sendable, so the checker, the gate and the email lane all agree):
   1. a role address with phone digits glued on (2300enquiries@, 1462420201enquiries@) - never, mailto or not;
   2. a malformed mail domain ('info@www.example.co.uk'); a mailbox that is never the right door for a repairs
      enquiry (investor.relations@, press@ / features@, security@, an office abroad like dubai@, the 'imfo@' typo);
      a branch / department word cut short when read from the page ('troudgreen@' for stroudgreen@, 16 Dec);
      B4: a valuations / sales / new-homes / viewings / bookings / tenants / applicants / careers / accounts inbox
      (rules.wrong_department; R2 round 5 #335 Mylako valuations@, #4032 Circle Residential viewings@) - a firm with
      only such an inbox waits for a general / management address (hold_wrong_department);
   3. published on the firm's OWN website (source own_site) - Ray's lists / imports only when the crawl found the
      address on the site too; a paid checker's 'good' still counts when one is set up;
   4. seen on that site within seen_days (90; contacts.seen_at, refreshed by every crawl that finds it again);
   5. on the firm's own domain or its twin (stackandbonner.com for stackandbonner.co.uk) - an address on another
      company's domain (the site now redirects there: cbgapm.com for cbgarobson.com) is held;
   6. never an address that bounced anywhere before - the exact address (suppression, Ray's dead addresses) AND the
      same mailbox at a twin domain;
   7. a domain whose server answered 5.4.1 (recipient rejected / relay denied) to us or to Ray is not retried;
  at send time (pick_contact), as well:
   8. MX resolves NOW (DNS only; lookup trouble = try later);
   9. the firm's site was checked within site_days (60) - an older check means the site may be dead / parked / moved.
Read-only report: python -m leadbot.outreach_mail.address_rules --report [--examples 15] [--no-mx]
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone

GLUED = re.compile(r"^(?:\+?44|0)?\d{3,}[a-z]")
# ENH2 16 Dec (today's queue): mailboxes that are never the right door for a property-repairs enquiry - investor
# relations, the press desk, IT security, an office abroad - and the common 'info' typo published by mistake.
WRONG_DOOR = re.compile(r"^(?:investors?|investor[._-]?relations|ir|press|media|pr|features|editor(?:ial)?|newsdesk|"
                        r"news|security|infosec|it|ithelp|helpdesk|webmaster|dubai|abudhabi|spain|marbella|india|"
                        r"mumbai|usa|newyork|hongkong|singapore|lagos|nigeria|ghana|imfo|inof|ifno)$")
# Ray 16 Dec 14:40 Tbilisi ('resume tomorrow, stricter' after the 4/55 bounce stop): a free personal mailbox is an
# individual subscriber (PECR), never a firm's; and a branch / department mailbox with no person's name is the usual
# dead door (stroudgreen@hobarts, belsizepark@stones both bounced) - held while the firm publishes a main address.
FREE_MAIL = frozenset({"gmail.com", "googlemail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "outlook.co.uk",
                       "live.com", "live.co.uk", "msn.com", "yahoo.com", "yahoo.co.uk", "ymail.com", "icloud.com",
                       "me.com", "mac.com", "aol.com", "aol.co.uk", "btinternet.com", "btopenworld.com", "sky.com",
                       "virginmedia.com", "ntlworld.com", "blueyonder.co.uk", "talktalk.net", "tiscali.co.uk",
                       "protonmail.com", "proton.me", "gmx.com", "gmx.co.uk", "mail.com", "zoho.com", "yandex.com"})
ROLE = re.compile(r"^(?:info|information|enquiries|enquiry|enq|inquiries|hello|hi|contact|contactus|office|mail|"
                  r"admin|lettings?|sales|management|manager|property|properties|propertymanagement|pm|block|"
                  r"blockmanagement|estates?|team|reception|general|maintenance|repairs|operations|ops|services|"
                  r"customerservices?|support|bookings?|accounts)$")
TWO_LEVEL = ("co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "net.uk", "me.uk", "com.au", "co.nz")
NO_RETRY_KIND = "email_domain"


def cfg(ctx) -> dict:
    try:
        c = ctx.limits.get("email", "address_rules", default=None)
    except Exception:                                            # noqa: BLE001
        c = None
    from collections.abc import Mapping                          # Limits hands out read-only mappingproxy views:
    return dict(c) if isinstance(c, Mapping) else {"enabled": True}   # isinstance(c, dict) was always False -> defaults


def enabled(ctx) -> bool:
    return bool(cfg(ctx).get("enabled", True))


def ensure_columns(db) -> None:
    if "seen_at" not in {r["name"] for r in db.all("PRAGMA table_info(contacts)")}:
        db.execute("ALTER TABLE contacts ADD COLUMN seen_at TEXT")      # last crawl that found it on the firm's site


def _get(c, key, default=None):
    try:
        v = c[key]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def domain_of(email: str) -> str:
    return (email or "").rsplit("@", 1)[-1].strip().lower().rstrip(".")


def twin_key(domain: str | None) -> str:
    """'stack-and-bonner.co.uk' / 'stackandbonner.com' -> 'stackandbonner' (the name without the ending)."""
    d = (domain or "").lower().strip(".")
    d = d.removeprefix("www.")
    parts = d.split(".")
    n = 3 if ".".join(parts[-2:]) in TWO_LEVEL else 2
    reg = parts[-n:] if len(parts) >= n else parts
    return reg[0].replace("-", "") if reg else ""


_NR_CACHE: dict[str, tuple[float, set[str]]] = {}
NR_TTL_S = 60.0


def no_retry_domains(db) -> set[str]:
    """Domains that answered 5.4.1 (kept a minute per database: the checker asks for every address)."""
    import time
    key = str(getattr(db, "path", id(db)))
    hit = _NR_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < NR_TTL_S:
        return hit[1]
    out = _no_retry_domains(db)
    _NR_CACHE[key] = (time.monotonic(), out)
    return out


def _no_retry_domains(db) -> set[str]:
    """Domains that answered 5.4.1: suppression kind email_domain + the bot's and Ray's past 5.4.1 bounces."""
    out: set[str] = set()
    try:
        out |= {r["value"] for r in db.all("SELECT value FROM suppression WHERE kind=?", (NO_RETRY_KIND,))}
    except Exception:                                            # noqa: BLE001
        pass
    try:
        for r in db.all("SELECT json_extract(data,'$.to') AS a FROM events WHERE type='bounce_hard' "
                        "AND json_extract(data,'$.status')='5.4.1'"):
            if r["a"]:
                out.add(domain_of(r["a"]))
    except Exception:                                            # noqa: BLE001
        pass
    try:
        out |= {r["domain"] for r in db.all("SELECT domain FROM ray_dead_addresses WHERE status='5.4.1'") if r["domain"]}
    except Exception:                                            # noqa: BLE001 - table not created yet
        pass
    return {d for d in out if d}


def bounced_twin(db, email: str) -> str | None:
    """The same mailbox that bounced at a twin domain (info@acme.com bounced -> info@acme.co.uk held)."""
    local, dom = (email or "").lower().split("@", 1) if "@" in (email or "") else ("", "")
    if not local:
        return None
    key = twin_key(dom)
    rows = []
    try:
        rows += [r["value"] for r in db.all("SELECT value FROM suppression WHERE kind='email' AND value LIKE ? AND "
                                            "(source IN ('bounce','ray_bounce','bounces') OR reason LIKE 'bounced%' "
                                            "OR reason LIKE '%bounced%')", (local + "@%",))]
    except Exception:                                            # noqa: BLE001
        pass
    try:
        rows += [r["address"] for r in db.all("SELECT address FROM ray_dead_addresses WHERE address LIKE ?",
                                              (local + "@%",))]
    except Exception:                                            # noqa: BLE001
        pass
    for a in rows:
        d = domain_of(a)
        if a.split("@")[0] == local and d != dom and key and twin_key(d) == key:
            return a
    return None


_NAME_STOP = {"property", "properties", "management", "managing", "block", "blocks", "estate", "estates", "london",
              "lettings", "letting", "homes", "residential", "services", "group", "limited", "ltd", "llp", "and", "the",
              "agents", "agency", "partners", "company", "co", "uk", "real", "asset", "assets", "housing", "lets"}


def same_name(firm_name: str | None, dom: str, source_url: str | None = None) -> bool:
    """The address's domain is the firm's own renamed site, not another company's: the page we found it on is on that
    domain AND the domain carries a distinctive word of the firm's name (16 Dec: Rushbrook & Rathbone -> rushbrook.co,
    Canonbury Management -> canonbury.management, Watsons Letting -> watsonslb.co.uk; Robson Property Management ->
    cbgapm.com stays held)."""
    from urllib.parse import urlparse
    src = (urlparse(source_url or "").hostname or "").lower().removeprefix("www.")
    if not src or not (src == dom or src.endswith("." + dom)):
        return False
    label = twin_key(dom)
    words = [w for w in re.split(r"[^a-z0-9]+", (firm_name or "").lower()) if len(w) >= 5 and w not in _NAME_STOP]
    return any(w in label for w in words)


def _firm(ctx, c, firm):
    if firm is not None:
        return firm
    try:
        return ctx.db.one("SELECT id, name, domain, website, checked_at, status, company_no FROM firms WHERE id=?",
                          (_get(c, "firm_id"),))
    except Exception:                                            # noqa: BLE001
        return None


def static_hold(ctx, c, firm=None, now: datetime | None = None, no_retry: set[str] | None = None) -> str | None:
    """Why this address is held back from cold email (None = fine). No network."""
    if not enabled(ctx):
        return None
    conf = cfg(ctx)
    email = str(_get(c, "email", "")).strip().lower()
    local, _, dom = email.partition("@")
    if GLUED.match(local):
        return "phone digits glued to the address"
    if dom.startswith("www.") or ".www." in dom or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", dom):
        return "malformed mail domain"
    if WRONG_DOOR.match(local):
        return "not a mailbox for a property enquiry (investors / press / IT security / an office abroad / typo)"
    cut = _cut(email)
    if cut:                                                      # BLOCKB 16 Dec: troudgreen@ for stroudgreen@
        return f"looks cut short when read from the page ({local}@ - '{cut}' without its first letter)"
    if conf.get("hold_wrong_department", True) and _wrong_department(email):
        return ("a valuations / sales / new-homes / viewings / bookings / tenants / careers / accounts inbox: not the "
                "door for a repairs pitch (held until a general or management address is found)")
    if dom in FREE_MAIL:
        return "a free personal mailbox (gmail / hotmail ...): an individual, not the firm (PECR)"
    if _get(c, "verify_status") != "good":                       # a paid checker's 'good' still counts
        if not _get(c, "published_on_own_site", 0):           # a list / import counts once the crawl finds it there
            return "not published on the firm's own website (a list or an import)"
        seen = str(_get(c, "seen_at", "") or _get(c, "created_at", "") or "")
        days = int(conf.get("seen_days", 90))
        now = now or datetime.now(timezone.utc)
        if not seen or seen[:19] < (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"):
            return f"not seen on their website in the last {days} days"
    f = _firm(ctx, c, firm)
    fdom = (_get(f, "domain", "") if f is not None else "").lower()
    if fdom and dom != fdom and not dom.endswith("." + fdom) and twin_key(dom) != twin_key(fdom) \
            and not same_name(_get(f, "name", "") if f is not None else "", dom, _get(c, "source_url", "")):
        return f"address at another domain than the firm's ({dom}, firm {fdom}: site moved / redirects)"
    if conf.get("prefer_main_address", True) and not ROLE.match(local) and not _person(c, email) and _branch(email):
        main = _main_address(ctx, _get(c, "firm_id"), _get(c, "id"), fdom or dom)
        if main:
            return f"a branch / department mailbox while the firm's main address exists ({main})"
    twin = bounced_twin(ctx.db, email)
    if twin:
        return f"the same mailbox bounced at a twin domain ({twin})"
    nr = no_retry if no_retry is not None else no_retry_domains(ctx.db)
    if dom in nr or (fdom and fdom in nr):
        return "their mail server rejected us before (5.4.1): the domain is not retried"
    return None


def _cut(email: str) -> str | None:
    try:
        from leadbot.checker.rules import cut_place
        return cut_place(email)
    except Exception:                                            # noqa: BLE001
        return None


def _wrong_department(email: str) -> bool:
    try:
        from leadbot.checker.rules import wrong_department
        return bool(wrong_department(email))
    except Exception:                                            # noqa: BLE001
        return False


def _person(c, email: str) -> bool:
    """B4: a stored first name counts only when it is a real person's (rules.person_first_name) - 'Valuations' /
    'Sales' / a place stored as a first name is not one."""
    first = str(_get(c, "first_name", "") or "").strip()
    if not first:
        return False
    try:
        from leadbot.checker.rules import person_first_name
        return bool(person_first_name(first, email))
    except Exception:                                            # noqa: BLE001
        return True


def _branch(email: str) -> bool:
    """A branch / department inbox named after a place (belsizepark@, stroudgreen@) - the checker's own rule."""
    try:
        from leadbot.checker.rules import branch_inbox
        return bool(branch_inbox(email))
    except Exception:                                            # noqa: BLE001
        return False


def _main_address(ctx, firm_id, contact_id, dom: str) -> str | None:
    """A live role address (info@, enquiries@ ...) the firm publishes on its own domain, other than this one."""
    if not firm_id or not dom:
        return None
    try:
        rows = ctx.db.all("SELECT id, email FROM contacts WHERE firm_id=? AND COALESCE(dead,0)=0 "
                          "AND COALESCE(published_on_own_site,0)=1 AND COALESCE(verify_status,'') NOT IN "
                          "('bad','invalid','disposable')", (firm_id,))
    except Exception:                                            # noqa: BLE001
        return None
    for r in rows:
        e = str(r["email"] or "").lower()
        lp, _, d = e.partition("@")
        if r["id"] != contact_id and ROLE.match(lp) and (d == dom or d.endswith("." + dom) or twin_key(d) == twin_key(dom)) \
                and not ctx.db.is_suppressed("email", e) and not _wrong_department(e):   # B4: bookings@ is no main door
            return e
    return None


def _mx_lookup(domain: str) -> bool | None:
    from leadbot.checker.apis import mx_lookup
    return mx_lookup(domain)


MX_LOOKUP = _mx_lookup          # tests swap this (no DNS in tests)


def send_hold(ctx, c, firm=None, mx=None, now: datetime | None = None, no_retry: set[str] | None = None,
              officer_lookup: bool = True) -> str | None:
    """static_hold + never a director's named address (Ray's rule: checker/officers.py, fails closed) + MX now + a
    recent check of the firm's site (the email lane, just before sending)."""
    why = static_hold(ctx, c, firm, now, no_retry)
    if why:
        return why
    f = _firm(ctx, c, firm)
    try:                                                # whatever the address-rules switch says: Ray's rule
        from leadbot.checker.officers import director_hold
        from leadbot.checker.rules import place_names
        why = director_hold(ctx, c, f, lookup=officer_lookup, places=place_names(ctx))
    except Exception as e:                              # noqa: BLE001 - a rule error never sends: hold
        why = f"director check failed ({type(e).__name__}): held"
    if why or not enabled(ctx):
        return why
    conf = cfg(ctx)
    now = now or datetime.now(timezone.utc)
    checked = str(_get(f, "checked_at", "") or "") if f is not None else ""
    days = int(conf.get("site_days", 60))
    if checked and checked[:19] < (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"):
        return f"the firm's site was not checked in the last {days} days (may be dead / parked / moved)"
    if mx is None:
        mx = MX_LOOKUP(domain_of(_get(c, "email", "")))
    if mx is False:
        return "no mail server (MX) for the domain now"
    if mx is None:
        return "mail server lookup failed just now (tried again later)"
    return None


def mark_no_retry(db, address: str, status: str, why: str) -> None:
    """After a 5.4.1: the whole domain is not cold-emailed again (never deleted; forms are not affected)."""
    if (status or "") == "5.4.1" and "@" in (address or ""):
        _NR_CACHE.pop(str(getattr(db, "path", id(db))), None)
        reason = f"5.4.1 recipient rejected ({why[:80]}): domain not retried for cold email"
        db.execute("INSERT OR IGNORE INTO suppression(kind, value, reason, source) VALUES (?,?,?,?)",
                   (NO_RETRY_KIND, domain_of(address), reason, "bounce"))


# ---------------------------------------------------------------- read-only report
def _ro_ctx(db_path=None):
    from types import SimpleNamespace

    from leadbot.audit import RODB
    from leadbot.config import load_settings
    from leadbot.limits import Limits
    s = load_settings()
    db = RODB(db_path or s.db_path)
    lim = Limits(s.limits_path)
    try:
        from leadbot import appsettings
        lim.attach_overlay(lambda: appsettings.rows(db), appsettings.apply)
    except Exception:                                            # noqa: BLE001 - Ray's overrides are extra here
        pass
    return SimpleNamespace(db=db, limits=lim, settings=s, dry_run=False, now=lambda: datetime.now(timezone.utc),
                           paused=False)


def report(ctx, examples: int = 15, mx: bool = True, limit: int = 3000) -> str:
    from concurrent.futures import ThreadPoolExecutor

    from leadbot.checker.check import base_sendable
    from leadbot.checker.rules import place_names
    from leadbot.outreach_mail.common import contact_rank
    from leadbot.outreach_mail.sender import candidates
    db = ctx.db
    queue = candidates(ctx, limit)
    try:
        places = place_names(ctx)
    except Exception:                                            # noqa: BLE001
        places = ()
    nr = no_retry_domains(db)
    rows, doms = [], set()
    for fid, kind in queue:
        f = db.one("SELECT id, name, domain, website, checked_at, status, channel FROM firms WHERE id=?", (fid,))
        cs = sorted(db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0", (fid,)),
                    key=lambda r: (contact_rank(r, places), r["id"]))
        rows.append((f, kind, cs))
        doms |= {domain_of(c["email"]) for c in cs}
    mxs = {}
    if mx and doms:
        with ThreadPoolExecutor(16) as ex:
            mxs = dict(zip(sorted(doms), ex.map(MX_LOOKUP, sorted(doms))))
    out = {"firms": 0, "old": 0, "new": 0, "changed": 0}
    held_why: dict[str, int] = {}
    held_ex: list[str] = []
    changed_ex: list[str] = []
    for f, kind, cs in rows:
        out["firms"] += 1
        old = next((c for c in cs if base_sendable(ctx, c)), None)
        new, whys = None, []
        for c in cs:
            if not base_sendable(ctx, c):
                continue
            why = send_hold(ctx, c, f, mx=mxs.get(domain_of(c["email"])) if mx else True, no_retry=nr)
            if why is None:
                new = c
                break
            whys.append((c["email"], why))
        out["old"] += bool(old)
        out["new"] += bool(new)
        name = f"{(f['name'] or '')[:34]} ({f['domain']}, {kind})"
        if old and not new:
            for _e, w in whys[:1]:
                k = re.sub(r"\(.*", "", w).strip()
                held_why[k] = held_why.get(k, 0) + 1
            if len(held_ex) < examples:
                held_ex.append(f"  HELD {name}: " + "; ".join(f"{e} - {w}" for e, w in whys[:3]))
        elif old and new and old["id"] != new["id"]:
            out["changed"] += 1
            if len(changed_ex) < examples:
                changed_ex.append(f"  OTHER ADDRESS {name}: {old['email']} -> {new['email']} "
                                  f"({next((w for e, w in whys if e == old['email']), '')})")
    head = (f"Queue in send order: {out['firms']} firms; sendable under the old rule {out['old']}; "
            f"under the new rule {out['new']}; held back {out['old'] - out['new']}; another address picked "
            f"{out['changed']}")
    lines = ["Cold email: addresses that will arrive (read-only; DNS MX lookups only, no SMTP probing)", head]
    lines += [f"  held: {k} {v}" for k, v in sorted(held_why.items(), key=lambda x: -x[1])]
    lines += held_ex + changed_ex
    bounced = db.all("SELECT c.*, json_extract(e.data,'$.status') AS st FROM events e JOIN contacts c ON "
                     "lower(c.email)=lower(json_extract(e.data,'$.to')) WHERE e.type='bounce_hard' ORDER BY e.id DESC "
                     "LIMIT 10")
    if bounced:
        lines.append("Past bounces, judged as if they were new (suppression and the bounce's own 5.4.1 ignored):")
        for b in bounced:
            c = dict(b)
            c.update(dead=0, verify_status=None)
            why = static_hold(ctx, c, no_retry=set())
            lines.append(f"  {c['email']} ({b['st']}): " + (f"HELD - {why}" if why else "would still pass (no honest "
                                                                                        "signal before sending)"))
    lines.append("Catch-all hints: none can be read honestly without asking their mail server (never done).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.outreach_mail.address_rules",
                                 description="Read-only: which queued cold emails pass the address rules.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--examples", type=int, default=15)
    ap.add_argument("--no-mx", action="store_true", help="skip the live MX (DNS) lookups")
    a = ap.parse_args(argv)
    print(report(_ro_ctx(), examples=min(max(a.examples, 0), 50), mx=not a.no_mx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
