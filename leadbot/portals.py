"""Supplier portals and open DPS/frameworks: a second route to 'approved contractor' (agent 10, 15 Dec).

A curated list of free (and a few paid) registrations that London housing associations, councils, consortia and
big repairs contractors use to find contractors like ConstFix. Once a month the bot checks each page is still up and
puts 'register here' tasks in Ray's Telegram queue (kind 'portal'), best first, a few at a time. It never creates
accounts, fills applications or accepts terms (docs/MEMORY.md: ask Ray before signing up to supplier portals).
A portal is queued once; when Ray marks it done or dismisses it, it is never queued again.

Facts used in the 'what you need' notes come from docs/MEMORY.md: CHAS and SafeContractor (both SSIP, valid to
01/04/2027), £5m public liability, £10m employers' liability, PI £100k.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .facts import AREA_WORDING, FACTS, MAY_NAME_CLIENTS


@dataclass(frozen=True)
class Portal:
    key: str
    name: str
    url: str              # where Ray registers
    covers: str           # who buys through it
    need: str             # what registration needs / costs
    why: str              # why it's worth Ray's time
    priority: int = 2     # 1 = do first
    free: bool = True
    check_url: str | None = None   # page the monthly check fetches (defaults to url)


PORTALS: list[Portal] = [
    Portal("find_a_tender_cdp", "Find a Tender (central digital platform): supplier registration",
           "https://www.find-tender.service.gov.uk/",
           "every UK public buyer (councils, housing associations, NHS, schools)",
           "Free. GOV.UK One Login, then register ConstFix Ltd and get its PPON number (needs company number, "
           "address, basic company details).",
           "Since 1 April 2026 suppliers must be registered here to win public contracts of £30,000+ inc VAT; "
           "buyers like Notting Hill Genesis ask for the PPON.", 1),
    Portal("london_tenders_portal", "London Tenders Portal (ProContract)", "https://procontract.due-north.com/register",
           "about 23 London boroughs (Bexley, Brent, Bromley, City of London, Croydon, Ealing, Enfield, Greenwich, "
           "Hackney, Hammersmith & Fulham, Haringey, Harrow, Hounslow, Islington, Kingston, Lewisham, Merton, "
           "Redbridge, Richmond, Southwark, Sutton, Tower Hamlets, Waltham Forest) and some housing associations",
           "Free. Register once, pick repairs/maintenance categories to get email alerts.",
           "Boroughs invite quotes for jobs under £100k from suppliers registered here (Merton says so), and "
           "Haringey's in-house repairs service is procuring repairs subcontractors in 2026.", 1,
           check_url="https://www.londontenders.org/"),
    Portal("delta_esourcing", "Delta eSourcing (supplier account)",
           "https://www.delta-esourcing.com/delta/signup.html?userType=supplier",
           "Peabody, Newham Council, Metropolitan Thames Valley and 500+ public bodies",
           "Free supplier account. Peabody also checks suppliers through Alcumus SafeContractor (ConstFix has it) "
           "for work over £30,000.",
           "Peabody's own 'become a supplier' page sends contractors here.", 1,
           check_url="https://www.delta-esourcing.com/"),
    Portal("lq_supplier_portal", "L&Q supplier portal (In-Tend)",
           "https://in-tendhost.co.uk/lqsupplychainmanagement/aspx/Home",
           "L&Q (95,000 homes, London and South East), incl. its disrepair / reactive repairs DPS",
           "Free registration.",
           "L&Q runs Dynamic Purchasing Systems for disrepair and reactive repairs that new suppliers can join.", 1),
    Portal("southern_housing_mytenders", "Southern Housing (MyTenders)", "https://southernhousing.mytenders.co.uk/",
           "Southern Housing (London responsive repairs and voids)",
           "Free to register. Approved suppliers need SSIP (CHAS counts), public liability £2m, employers' "
           "liability £10m; PI £2m on some contracts (ConstFix PI is £100k, so check per tender).",
           "Their London repairs and voids work runs through a DPS that contractors can join at any time.", 1,
           check_url="https://www.southernhousing.org.uk/about-us/procurement"),
    Portal("ccs_rm6241", "Crown Commercial Service: Housing Maintenance & Repair DPS (RM6241)",
           "https://supplierregistration.cabinetoffice.gov.uk/dps/RM6241",
           "councils, housing associations and other public bodies across the UK",
           "Free; open to new suppliers until 23 Feb 2029. Read the bid pack and 'Supplier guide - how to apply'.",
           "A national marketplace for reactive and planned repairs and void works; buyers shortlist suppliers "
           "from it without a full tender.", 1),
    Portal("pfh_dps", "Procurement for Housing: Responsive Repairs, Voids & Associated Works DPS",
           "https://procurementforhousing.co.uk/become-a-supplier/",
           "PfH's 900+ social landlord members (England, Wales, NI); lots incl. General Repairs & Joinery, "
           "Plumbing & Heating, Electrical, Specialist Works",
           "Free to apply (applications via PfH's In-Tend portal: https://in-tendhost.co.uk/procurementforhousing/"
           "aspx/).",
           "Housing associations call off small repairs and voids work from qualified DPS suppliers by lot.", 1),
    Portal("lhc_repairs_dps", "LHC Procurement Group: Repairs and Maintenance DPS (In-Tend)",
           "https://www.in-tendhost.co.uk/lhc/aspx/Home",
           "LHC's public-sector clients in London and the South East (councils, housing associations, schools)",
           "Free registration on In-Tend.",
           "A DPS for repair, disrepair and maintenance works to building fabric, set up in 2025 with London lots.",
           1),
    Portal("axis_lsc", "AXIS Europe / Local Supply Chain (subcontractor portal)",
           "https://app.localsupplychain.co.uk/signin/lsc",
           "AXIS (big London responsive repairs contractor for housing associations and councils) and other "
           "main contractors using Local Supply Chain",
           "Free profile; the premium tier is optional. CHAS has a partnership with Local Supply Chain.",
           "Main repairs contractors subcontract London trades and voids work to local firms they find here.", 1,
           check_url="https://www.localsupplychain.co.uk/"),
    Portal("clarion_atamis", "Clarion Housing Group e-sourcing (Atamis)",
           "https://atamis-clarionhousing.my.site.com/s/Welcome",
           "Clarion (UK's largest housing association, big London stock)",
           "Free. Clarion prefers Achilles 'Silver +' status (paid) but says not having it doesn't bar you.",
           "All Clarion tenders are notified through this portal.", 2),
    Portal("firstport_contractor", "FirstPort approved contractors",
           "https://www.firstport.co.uk/about-us/contractors-suppliers/",
           "FirstPort (one of the biggest UK block managers)",
           "Needs SafeContractor (ConstFix has it), credit checks, insurance proof, H&S policy; jobs then go "
           "out to tender among approved suppliers.",
           "A national block manager that keeps an approved local contractor list.", 2),
    Portal("wandle_open_framework", "Wandle Housing: Supply Chain Partners (Trades) open framework",
           "https://www.find-tender.service.gov.uk/Notice/071605-2025",
           "Wandle Housing Association (south London)",
           "Free (via ProContract). The first window closed 17 Dec 2025; it can re-open each year, so watch for the "
           "re-opening notice.",
           "SME-friendly lots for responsive repairs, voids/disrepair and damp & mould works.", 2),
    Portal("sutton_housing_supply_chain", "Sutton Housing Partnership: repairs & voids supply chain",
           "https://www.find-tender.service.gov.uk/Notice/059919-2025",
           "Sutton Housing Partnership (7,500 homes, LB Sutton)",
           "Free. Market engagement notice: book onto engagement and register on the London Tenders Portal.",
           "They are building a supply chain for responsive repairs, voids and associated works alongside their "
           "in-house team.", 2),
    Portal("constructionline", "Constructionline (accreditation, paid)", "https://www.constructionline.co.uk/",
           "many councils, housing associations and main contractors ask for it",
           "Paid membership (Ray to decide; nothing paid without his OK).",
           "Some buyers' pre-qualification asks for Constructionline Gold; CHAS + SafeContractor already cover SSIP.",
           3, free=False),
    Portal("achilles", "Achilles (supplier assurance, paid)", "https://my.achilles.com/join-community?communitycode=ANT",
           "Clarion and other large buyers",
           "Paid (Ray to decide).", "Clarion prefers Achilles Silver + status for its suppliers.", 3, free=False),
]

# ---------------------------------------------------------------- registration sheet (facts: docs/MEMORY.md s.2)
COMPANY = {
    "name": "ConstFix Ltd",
    "number": "12550743",
    "registered": "registered in England and Wales",
    "registered_office": "71-75 Shelton Street, London WC2H 9JQ",
    "other_office": "Level One, Basecamp Liverpool, 49 Jamaica Street, Liverpool L1 0AH",
    "director": "Giorgi Tsatiashvili (Director)",
    "hs_contact": "Sulkhan Bordzger (Senior Manager; H&S and finance contact)",
    "contact_name": "Ray Tsatiashvili (Manager)",
    "email": "sales@constfix.co.uk",
    "phone": "020 3290 8568",
    "website": "constfix.co.uk",
    "team": "30+ tradespeople behind a lead team of 5",
    "waste": "Registered upper-tier waste carrier, broker and dealer CBDU545021",
    "warranty": FACTS["warranty"],
}
ACCREDITATIONS = [("CHAS (standard)", "CHAS-29025871", date(2027, 4, 1)),
                  ("SafeContractor", "UP0952", date(2027, 4, 1))]
# ConstFix's own documents with an expiry date in docs/MEMORY.md (s.2). Renewed dates can be stored in kv
# 'doc_expiry:<key>' (YYYY-MM-DD) with set_expiry(), e.g. from a Telegram command, without a code change.
DOCS = [
    ("chas", "CHAS accreditation (CHAS-29025871)", date(2027, 4, 1)),
    ("safecontractor", "SafeContractor certificate (UP0952)", date(2027, 4, 1)),
    ("public_liability", "Public liability insurance (£5m, Zurich)", date(2027, 7, 4)),
]
REMIND_DAYS = (60, 30, 7)
INSURANCE_LINES = [("Public liability", "£5m", date(2027, 7, 4)), ("Employers' liability (Zurich)", "£10m", None),
                   ("Professional indemnity", "£100k", None)]
# CPV codes to tick on portals that ask for categories (repairs/maintenance trades ConstFix does).
CPV_TO_TICK = [
    ("50700000", "Repair and maintenance services of building installations"),
    ("45453000", "Overhaul and refurbishment work"),
    ("45262690", "Refurbishment of run-down buildings"),
    ("45330000", "Plumbing and sanitary works"),
    ("45310000", "Electrical installation work"),
    ("45261900", "Roof repair and maintenance work"),
    ("45421000", "Joinery work"),
    ("45442100", "Painting work"),
    ("45410000", "Plastering work"),
    ("45430000", "Floor and wall covering work"),
    ("45262500", "Masonry and bricklaying work"),
]
DESCRIPTION_50 = (
    "ConstFix Ltd is a London repairs and maintenance contractor for managing agents, block managers, housing "
    "associations, landlords and insurers, mainly in blocks of flats. Our 30+ tradespeople cover plumbing, electrics, "
    "leaks, damp and mould, roofs, fire doors, voids and refurbishment across London and the towns within about an "
    "hour of it.")
DESCRIPTION_150 = (
    "ConstFix Ltd is a London repairs and maintenance contractor working for managing agents, block managers, housing "
    "associations, landlords and letting agents, insurers and loss adjusters. Most of our work is in blocks of flats. "
    "A lead team and 30+ tradespeople cover plumbing, electrics, carpentry, drainage and gutters; leak detection, "
    "escape-of-water make-safe and reinstatement; damp and mould; roofs; fire doors (FD30 and FD60, closers, seals "
    "and fire stopping); doors, locks and glazing; voids and refurbishment, kitchens, bathrooms, decorating and "
    "flooring; masonry, brickwork and repointing; access and waste removal. We work across London and the towns "
    "within about an hour of it, offer a 24/7 emergency call-out, quote every job before work starts and give a "
    "12-month warranty. We are CHAS and SafeContractor accredited, a registered waste carrier, and hold £5m public "
    "liability and £10m employers' liability insurance. Clients include Urang, Crabtree, IPM and Rendall & Rittner.")


def expiry_of(ctx, key: str) -> date:
    raw = ctx.db.kv_get(f"doc_expiry:{key}") if ctx is not None and hasattr(ctx, "db") else None
    if raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return next(d for k, _l, d in DOCS if k == key)


def set_expiry(ctx, key: str, until: date) -> bool:
    """Ray renewed a document: store the new expiry; reminders restart for the new date."""
    if key not in {k for k, _l, _d in DOCS}:
        return False
    ctx.db.kv_set(f"doc_expiry:{key}", until.isoformat())
    return True


def expiry_watch(ctx) -> list[str]:
    """Daily check (cheap): a Telegram reminder 60, 30 and 7 days before each ConstFix document expires, and once
    when it has expired. Each reminder is sent once per expiry date; if the bot was off at a step, only the most
    urgent due reminder is sent."""
    today = ctx.now().date()
    sent = []
    for key, label, _default in DOCS:
        until = expiry_of(ctx, key)
        left = (until - today).days
        if left < 0:
            steps = ["expired"]
        else:
            steps = [str(n) for n in sorted(REMIND_DAYS) if left <= n]      # most urgent first
        if not steps:
            continue
        flag = f"expiry_sent:{key}:{until.isoformat()}:{steps[0]}"
        if ctx.db.kv_get(flag):
            continue
        for st in steps:
            ctx.db.kv_set(f"expiry_sent:{key}:{until.isoformat()}:{st}", today.isoformat())   # no catch-up spam
        when = f"{until:%a %d %b %Y}".replace(" 0", " ")
        if steps[0] == "expired":
            text = (f"📄❗ {label} EXPIRED on {when}. Tenders and supplier portals will refuse it: renew it, then "
                    f"tell me the new expiry date.")
        else:
            text = (f"📄 {label} expires in {left} day{'s' if left != 1 else ''} ({when}). Renew it in time: "
                    f"tenders and supplier portals refuse expired documents. Tell me the new date once renewed.")
        ctx.notifier.send(text, kind="alert")       # TG-TIDY: Ray must renew it: stays in the chat when Calm
        ctx.db.log_event("doc_expiry_reminder", source="portals", data={"doc": key, "days_left": left})
        sent.append(text)
    return sent


def _accreditation_line(name: str, ref: str, until: date, today: date) -> str:
    if today > until:
        state = f"⚠️ EXPIRED {until:%d/%m/%Y}: renew before registering"
    elif (until - today).days <= 60:
        state = f"⚠️ expires {until:%d/%m/%Y}: renewal due soon"
    else:
        state = f"valid to {until:%d/%m/%Y} (check it's still current)"
    return f"• {name}: {ref}, {state}"


def registration_sheet(ctx, key: str | None = None) -> str:
    """Copy-ready facts for filling a supplier portal's form (docs/MEMORY.md only). Never bank, VAT, UTR or
    passwords: Ray types those himself."""
    today = ctx.now().date()
    portal = next((p for p in PORTALS if p.key == key), None) if key else None
    c = COMPANY
    lines = []
    if portal:
        lines += [f"📋 Registration sheet: {portal.name}", f"Register at: {portal.url}", f"Needs: {portal.need}", ""]
    else:
        lines += ["📋 ConstFix registration sheet", ""]
    lines += [
        "COMPANY",
        f"• Name: {c['name']} (private limited company, {c['registered']})",
        f"• Company number: {c['number']}",
        f"• Registered office: {c['registered_office']}",
        f"• Other office (only if a form asks for one): {c['other_office']}",
        f"• Website: {c['website']}",
        f"• Director: {c['director']}",
        "",
        "CONTACT FOR THIS PORTAL",
        f"• {c['contact_name']}",
        f"• Email: {c['email']}",
        f"• Phone: {c['phone']}",
        f"• H&S contact (if asked): {c['hs_contact']}",
        "",
        "WHAT WE DO",
        f"• Services: {FACTS['services']}",
        f"• Areas covered: {AREA_WORDING} (never write 'M25' or 'Home Counties')",
        f"• Team: {c['team']}",
        f"• {c['waste']}",
        f"• Warranty: {c['warranty']}",
        "• Clients you may name: " + ", ".join(MAY_NAME_CLIENTS[:4]),
        "",
        "ACCREDITATIONS",
        *[_accreditation_line(n, r, expiry_of(ctx, k), today)
          for (n, r, _u), k in zip(ACCREDITATIONS, ("chas", "safecontractor"))],
        "• Public check: SSIP Portal, search 'Constfix'",
        "",
        "INSURANCE",
        *[f"• {n}: {amt}" + (f" (to {(expiry_of(ctx, 'public_liability') if n == 'Public liability' else u):%d/%m/%Y})"
                             if u else "") for n, amt, u in INSURANCE_LINES],
        "",
        "CATEGORIES / CPV CODES TO TICK",
        *[f"• {code} {label}" for code, label in CPV_TO_TICK],
        "",
        "SHORT DESCRIPTION (50 words)",
        DESCRIPTION_50,
        "",
        "LONGER DESCRIPTION (150 words)",
        DESCRIPTION_150,
        "",
        "YOU FILL IN YOURSELF: bank details, VAT number, UTR, passwords and any sign-in codes. "
        "The bot never stores or types these.",
    ]
    return "\n".join(lines)


def sheet_command_hint(p: Portal) -> str:
    return f"Copy-ready answers: send /sheet {p.key}"


CHECK_EVERY_DAYS = 28
MAX_QUEUED_PER_RUN = 6


def _done(ctx, p: Portal) -> bool:
    """Queued before (any status) or marked done by Ray: never queue again."""
    if ctx.db.kv_get(f"portal_done:{p.key}"):
        return True
    return ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='portal' AND title=?", (title_of(p),)) is not None


def title_of(p: Portal) -> str:
    return f"Register: {p.name}"


def detail_of(p: Portal) -> str:
    cost = "" if ("free" in p.need.lower() or "paid" in p.need.lower()) else ("Free. " if p.free else "PAID. ")
    return (f"Who buys through it: {p.covers}. What you need: {cost}{p.need} Why: {p.why} "
            f"{sheet_command_hint(p)}. The bot never signs up for you; tap Done when registered.")


def page_up(ctx, p: Portal) -> bool | None:
    """True = page answered 200; False = gone (404/410 or no such host); None = couldn't tell (blocked, robots)."""
    try:
        page = ctx.fetcher.get(p.check_url or p.url, use_cache=False)
    except Exception:
        return None
    if page.ok:
        return True
    if page.status in (404, 410) or (page.error or "") in ("ConnectError", "UnsupportedProtocol"):
        return False
    return None


def run_monthly(ctx, force: bool = False) -> dict:
    """Check the portals and queue up to MAX_QUEUED_PER_RUN 'register here' tasks for Ray, best first."""
    out = {"checked": 0, "queued": 0, "down": [], "skipped_done": 0}
    if ctx.paused and not force:
        return out
    last = ctx.db.kv_get("portals_last_run")
    today = ctx.now().date()
    if last and not force and today - timedelta(days=CHECK_EVERY_DAYS) < date.fromisoformat(last):
        return out
    for p in sorted(PORTALS, key=lambda x: (x.priority, not x.free)):
        if _done(ctx, p):
            out["skipped_done"] += 1
            # items still waiting for Ray get the current wording and sheet (e.g. after an update)
            ctx.db.execute("UPDATE ray_queue SET detail=? WHERE kind='portal' AND title=? AND status='open'",
                           (detail_of(p), title_of(p)))
            if ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='portal' AND title=? AND status='open'", (title_of(p),)):
                ctx.db.kv_set(f"portal_sheet:{p.key}", registration_sheet(ctx, p.key))
            continue
        up = page_up(ctx, p)
        out["checked"] += 1
        ctx.db.kv_set(f"portal_checked:{p.key}", f"{today.isoformat()} {up}")
        if up is False:
            out["down"].append(p.key)
            ctx.db.log_event("portal_down", source="portals", data={"key": p.key, "url": p.check_url or p.url})
            continue
        if out["queued"] >= MAX_QUEUED_PER_RUN:
            continue
        ctx.db.queue_for_ray("portal", title_of(p), detail_of(p), p.url)
        ctx.db.kv_set(f"portal_sheet:{p.key}", registration_sheet(ctx, p.key))
        out["queued"] += 1
    ctx.db.kv_set("portals_last_run", today.isoformat())
    ctx.db.log_event("portals_run", source="portals", data=out)
    return out


def mark_done(ctx, key: str) -> bool:
    """Ray registered (e.g. from a Telegram command): never queue this portal again."""
    if key not in {p.key for p in PORTALS}:
        return False
    ctx.db.kv_set(f"portal_done:{key}", ctx.now().date().isoformat())
    ctx.db.execute("UPDATE ray_queue SET status='done' WHERE kind='portal' AND title=? AND status='open'",
                   (title_of(next(p for p in PORTALS if p.key == key)),))
    return True


def summary(ctx) -> str:
    """Plain-English status lines for reports: which portals are done, waiting, not yet queued."""
    done, waiting, later = [], [], []
    for p in sorted(PORTALS, key=lambda x: (x.priority, not x.free)):
        r = ctx.db.one("SELECT status FROM ray_queue WHERE kind='portal' AND title=? ORDER BY id DESC LIMIT 1",
                       (title_of(p),))
        if ctx.db.kv_get(f"portal_done:{p.key}") or (r and r["status"] == "done"):
            done.append(p.name)
        elif r and r["status"] == "open":
            waiting.append(p.name)
        elif not r:
            later.append(p.name)
    lines = [f"🏛 Supplier portals: {len(done)} registered, {len(waiting)} waiting for you, {len(later)} still to come"]
    if waiting:
        lines.append("   Waiting: " + "; ".join(waiting[:4]) + (" …" if len(waiting) > 4 else ""))
    return "\n".join(lines)
