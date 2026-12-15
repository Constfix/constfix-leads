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
]

FORM_STATUS_CONTACTED = {"Sent": "sent", "Probably sent (not confirmed)": "probably_sent",
                         "Filled - Ray to tick/submit": "filled_for_ray"}


def _parse_dec(day: str) -> str:
    d = int(day.split()[0])
    return date(2026, 12, d).isoformat()


def import_seed(db: DB, seed_dir: Path) -> dict:
    n = {"domains": 0, "names": 0, "forms_history": 0, "whatsapp_history": 0, "dnc": 0}
    if db.kv_get("seed_imported") == "1":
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
