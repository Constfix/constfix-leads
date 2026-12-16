"""Import the handover data (data/seed) into suppression + contact_history. Safe to run many times."""
from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from .db import DB, norm_domain

# MEMORY section 5: said no / asked us to stop
DNC_DOMAINS = ["wsrealestates.co.uk", "eastendsparerooms.com", "b3living.org.uk", "thesafetyeffect.co.uk",
               "consultmesh.co.uk"]
DNC_EMAILS = ["info@wsrealestates.co.uk", "admin@eastendsparerooms.com"]
DNC_PHONES = ["+44 7943 881076", "+44 7457 427143"]
DNC_NAMES = ["JF Property Partners", "WS Real Estates", "Eastend Sparerooms", "B3Living", "The Safety Effect"]

# MEMORY sections 5-7: clients, partners, team, warm leads, group-owned. Never cold-message.
NEVER_COLD_NAMES = [
    "Colin Bibra", "XL Property", "Homes of Heaven", "Rent My Block", "Reactik Services", "GPPM",
    "Preferred Management Solutions", "St Pancras Almshouses", "Serviceteam", "AWJ Construction",
    "London Fire Risk and Doors", "Hazard Free Safety", "ELM Group", "Arrow Leasehold", "Petty Son & Prestwich",
    "S.H. Properties", "Day and Bell", "Mayfords", "Managed Partnerships", "Rightio", "PM Estates", "Vestra",
    "Houghton Estates", "TN Sales", "FISco", "Synergy", "Lyss Homes", "Bakers Fire Safety", "Crawford",
    "Quadris", "Nicholls", "London Fire Door Consultants", "Lmv Property", "Lawsons & Daughters", "Northwood",
    "Urang", "Crabtree", "IPM", "Rendall & Rittner", "HML Group", "Fexco", "Encore", "RHW",
    # group-owned
    "Haslams", "Foxtons", "Prospect", "Charters", "Lomond", "JNP", "Intercounty", "LSL", "Brown & Merry",
    "Sequence", "Gascoigne-Pees", "Wilson Peacock", "Countrywide",
    # BLOCKB 16 Dec (lead): Ray's client Damp and Mould Solutions (sent us a real job 16 Dec, wants subcontractors);
    # clients / in talks under their other spellings (Reactik Ltd, Barosa ..., Denar Property Services). FISco (UK),
    # GPPM Group, XL Property Services, AWJ Construction, Rightio, Northwood: already matched by the names above.
    "Damp and Mould Solutions", "Reactik", "Barosa", "Denar", "Great Portland Property",
]
# Their own domains (live contact_history 16 Dec: Ray's sent mail / inbox with each firm; diag blockb-excl-1) that
# the seed exclude list doesn't have. Live then: GPPM's firm row (gppmgroup.co.uk, 'Great Portland Property Group')
# was still verified for email.
NEVER_COLD_DOMAINS = ["dampmouldsolutions.co.uk", "xl-property.co.uk", "gppmgroup.co.uk", "awjconstruction.co.uk",
                      "fiscouk.com", "reactikservicesltd.com", "rightio.co.uk"]
# MEMORY: the biggest competitors - never contacted, whatever lane (contractor lanes included).
COMPETITOR_NAMES = ["Xtra Maintenance", "Dayco"]
COMPETITOR_DOMAINS: list[str] = []          # not seen live yet: their names are matched under every spelling

FORM_STATUS_CONTACTED = {"Sent": "sent", "Probably sent (not confirmed)": "probably_sent",
                         "Filled - Ray to tick/submit": "filled_for_ray"}


def _parse_dec(day: str) -> str:
    d = int(day.split()[0])
    return date(2026, 12, d).isoformat()


def _norm_sup(kind: str, value: str) -> str:
    """The value as DB.suppress stores it."""
    v = value.strip().lower() if kind != "phone" else "".join(ch for ch in value if ch.isdigit())
    return (norm_domain(v) or v) if kind == "domain" else v


def exclusion_lists(seed_dir: Path | None) -> list[tuple[str, str, str, str]]:
    """Every exclusion list as (kind, value, reason, source): the seed exclude files, do-not-contact, never-cold
    clients / partners and competitors."""
    out: list[tuple[str, str, str, str]] = []
    if seed_dir is not None:
        for name, kind in (("exclude_domains.json", "domain"), ("exclude_names.json", "name")):
            try:
                vals = json.loads((Path(seed_dir) / name).read_text())
            except (OSError, ValueError):
                vals = []
            why = "exclude list (clients, groups, competitors, complaints)" if kind == "domain" else "exclude list"
            out += [(kind, v, why, "seed") for v in vals if isinstance(v, str) and v.strip()]
    out += [("domain", d, "asked us to stop / complained", "memory-5") for d in DNC_DOMAINS]
    out += [("email", e, "asked us to stop", "memory-5") for e in DNC_EMAILS]
    out += [("phone", p, "said no on WhatsApp", "memory-5") for p in DNC_PHONES]
    out += [("name", x, "asked us to stop", "memory-5") for x in DNC_NAMES]
    why = "client / partner / warm lead / group-owned (memory 5-7)"
    out += [("name", x, why, "memory-5-7") for x in NEVER_COLD_NAMES]
    out += [("domain", d, why, "memory-5-7") for d in NEVER_COLD_DOMAINS]
    out += [("name", x, "competitor (memory: biggest competitors)", "memory-competitors") for x in COMPETITOR_NAMES]
    out += [("domain", d, "competitor (memory: biggest competitors)", "memory-competitors") for d in COMPETITOR_DOMAINS]
    return out


def sync_exclusions(db: DB, seed_dir: Path | None) -> list[str]:
    """BLOCKB 16 Dec: the seed import runs once (kv seed_imported), so a name or domain added to these lists later
    never reached a running bot. On every start the lists are added to `suppression` - insert only: an existing row is
    never changed or removed. -> the values added (event exclusions_synced when any)."""
    # a row marked cleared (a form copy misread as a stop) is not 'have': the list puts it back in force
    have = {(r["kind"], r["value"]) for r in db.all("SELECT kind, value FROM suppression WHERE cleared IS NULL")}
    added: list[str] = []
    for kind, value, reason, source in exclusion_lists(seed_dir):
        key = (kind, _norm_sup(kind, value))
        if not key[1] or key in have:
            continue
        db.suppress(kind, value, reason, source)
        have.add(key)
        added.append(f"{kind}:{key[1]}")
    if added:
        db.log_event("exclusions_synced", data={"added": len(added), "values": added[:40]})
    return added


RESPONDERS_FILE = "edge_batch_responders.json"


def edge_human_responders(seed_dir: Path | None) -> list[str]:
    """Ray's 8-10 Dec Edge form batch: domains whose mail came back (any_response) and was NOT an automatic
    acknowledgement (ack_subject) - a person wrote back (research R2 round 2: Penge Churches HA and others)."""
    try:
        d = json.loads((Path(seed_dir) / RESPONDERS_FILE).read_text())
    except (OSError, ValueError, TypeError):
        return []
    acks = {str(x).strip().lower() for x in d.get("ack_subject") or []}
    return sorted({str(x).strip().lower() for x in d.get("any_response") or []} - acks - {""})


def sync_replied(db: DB, seed_dir: Path | None) -> list[str]:
    """BLOCKB P2 16 Dec: those firms are Ray's conversations, but contact_history held them as 'forms_used:sent,
    replied=0', so the 2-week form rotation would send them a cold form on 22-24 Dec. Every start: one contact_history
    row 'forms_used:replied' (replied=1, the same form date: no new touch) per such domain that has no replied row
    yet - insert only - and its firm, if verified / contacted, is marked 'replied'. -> the domains marked now."""
    added: list[str] = []
    for dom in edge_human_responders(seed_dir):
        d = norm_domain(dom) or dom
        if db.one("SELECT 1 FROM contact_history WHERE domain=? AND replied=1", (d,)):
            continue
        first = db.scalar("SELECT MIN(contacted_on) FROM contact_history WHERE domain=? AND source LIKE 'forms_used:%'",
                          (d,)) or "2026-12-09"
        db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                   "VALUES (?,?,?,?,?,1)", (d, None, "form", first, "forms_used:replied"))
        db.execute("UPDATE firms SET status='replied', updated_at=datetime('now') WHERE domain=? "
                   "AND status IN ('verified','contacted')", (d,))
        added.append(d)
    if added:
        db.log_event("replied_synced", data={"added": len(added), "domains": added[:40],
                                             "why": "a person answered Ray's 8-10 Dec form (edge batch)"})
    return added


def import_seed(db: DB, seed_dir: Path) -> dict:
    n = {"domains": 0, "names": 0, "forms_history": 0, "whatsapp_history": 0, "dnc": 0}
    if db.kv_get("seed_imported") == "1":
        sync_exclusions(db, seed_dir)
        sync_replied(db, seed_dir)
        return n
    for d in json.loads((seed_dir / "exclude_domains.json").read_text()):
        db.suppress("domain", d, "exclude list (clients, groups, competitors, complaints)", "seed")
        n["domains"] += 1
    for name in json.loads((seed_dir / "exclude_names.json").read_text()):
        db.suppress("name", name, "exclude list", "seed")
        n["names"] += 1
    for d in DNC_DOMAINS:
        db.suppress("domain", d, "asked us to stop / complained", "memory-5")
    for e in DNC_EMAILS:
        db.suppress("email", e, "asked us to stop", "memory-5")
    for p in DNC_PHONES:
        db.suppress("phone", p, "said no on WhatsApp", "memory-5")
    for name in DNC_NAMES:
        db.suppress("name", name, "asked us to stop", "memory-5")
    for name in NEVER_COLD_NAMES:
        db.suppress("name", name, "client / partner / warm lead / group-owned (memory 5-7)", "memory-5-7")
    n["dnc"] = len(DNC_DOMAINS) + len(DNC_EMAILS) + len(DNC_PHONES) + len(DNC_NAMES) + len(NEVER_COLD_NAMES)

    with open(seed_dir / "forms_used.csv", newline="") as f:
        for row in csv.DictReader(f):
            status = row["Status"].strip()
            db.execute(
                "INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES (?,?,?,?,?)",
                (norm_domain(row["Website"]), row["Firm"].strip(), "form", _parse_dec(row["Date"]),
                 "forms_used:" + FORM_STATUS_CONTACTED.get(status, "worked_not_sent")),
            )
            n["forms_history"] += 1
    with open(seed_dir / "whatsapp_log.csv", newline="") as f:
        for row in csv.DictReader(f):
            d, m, y = row["date"].split("/")
            db.execute(
                "INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                "VALUES (?,?,?,?,?,?)",
                (None, row["firm"].strip(), "whatsapp", f"{y}-{m}-{d}", "whatsapp_log:" + row["status"],
                 1 if row.get("their_reply") and row["status"] != "auto_reply" else 0),
            )
            if row.get("number"):
                db.execute("INSERT OR IGNORE INTO suppression(kind, value, reason, source) VALUES "
                           "('phone', ?, 'already messaged on WhatsApp (bot never uses WhatsApp)', 'whatsapp_log')",
                           ("".join(ch for ch in row["number"] if ch.isdigit()),))
            n["whatsapp_history"] += 1
    sync_exclusions(db, seed_dir)            # the never-cold domains and competitors (not in the lists above)
    sync_replied(db, seed_dir)               # people who answered Ray's 8-10 Dec forms
    db.queue_for_ray("prospect", "30 drafted prospects (14 Dec) waiting for your OK",
                     "Tap 'Send prospects' in Telegram to send them, one per firm, after a final dedupe check.")
    db.kv_set("seed_imported", "1")
    db.log_event("seed_imported", data=n)
    return n


ROTATION_STATUSES = {"Sent", "Probably sent (not confirmed)", "Filled - Ray to tick/submit",   # reached them
                     "Failed", "Captcha - left for Ray"}                                      # never reached them
# 'Skipped (no usable form)' is left alone: no form to rotate to.


def import_forms_rotation(db: DB, seed_dir: Path) -> int:
    """Ray (15 Dec): the forms from 8-10 Dec go into the 2-week rotation. Adds each firm once (status 'found') so
    the checker verifies it (corporate, form, exclude lists) before any form goes out. Runs once."""
    if db.kv_get("forms_rotation_imported") == "1":
        return 0
    from .checker import rules            # lazy: avoids an import cycle at start-up
    added = 0
    with open(seed_dir / "forms_used.csv", newline="") as f:
        for row in csv.DictReader(f):
            dom = norm_domain(row["Website"])
            if row["Status"].strip() not in ROTATION_STATUSES or not dom:
                continue
            if db.one("SELECT 1 FROM firms WHERE domain=?", (dom,)):
                continue
            # exclude lists / do-not-contact / clients: never put them in the rotation at all
            if rules.suppressed_domain(db, dom) or rules.suppressed_name(db, row["Firm"].strip()):
                continue
            db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                       (row["Firm"].strip(), dom, f"https://{dom}/", "forms_used", "found"))
            added += 1
    db.kv_set("forms_rotation_imported", "1")
    db.log_event("forms_rotation_imported", data={"firms": added})
    return added
