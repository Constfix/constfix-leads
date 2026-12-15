"""Registered-office addresses shared by thousands of companies: company-formation agents, virtual offices and
mail-forwarding addresses (agent 12, 16 Dec: SCAN SURVEYORS LTD was 'proved' by EC1V 2NX, 124 City Road).
A firm's registered postcode at one of these, seen on a website, says nothing about whose website it is: on its
own it is never proof (the company number on the site still is). Add more in config/tunable.yaml under
checker.virtual_office_postcodes; this list is the built-in floor."""
from __future__ import annotations

import re

VIRTUAL_OFFICE_POSTCODES = {
    "EC1V 2NX",   # 124-128 City Road / Kemp House, 152-160 City Road
    "EC1V 4PW",   # 128 City Road (older address)
    "WC2H 9JQ",   # 71-75 Shelton Street, Covent Garden
    "N1 7GU",     # 20-22 Wenlock Road
    "EC2A 4NE",   # 86-90 Paul Street
    "WC1N 3AX",   # 27 Old Gloucester Street
    "W1W 7LT",    # 167-169 / 85 Great Portland Street
    "W1B 3HH",    # 207 Regent Street
    "EC4M 7JN",   # 35-37 Ludgate Hill
    "W1T 6EB",    # Silverstream House, 45 Fitzroy Street
    "W8 6BD",     # 219 Kensington High Street
    "E16 2DQ",    # International House, 12 Constance Street
    "E1 0SG",     # 5 Brayford Square
    "E2 8DD",     # Perseverance Works, Kingsland Road
    "N21 3NA",    # 1 Kings Avenue, Winchmore Hill
    "HA4 7AE",    # College House, 17 King Edwards Road, Ruislip
    "DN6 8DA",    # 43 Owston Road, Carcroft
    "IP28 7DE",   # 82 James Carter Road, Mildenhall
    "HR5 3DJ",    # 61 Bridge Street, Kington
    "BH16 6FA",   # Lytchett House, Freeland Park, Poole
    "S63 5DB",    # Enterprise Court, Farfield Park, Rotherham
    "B3 1RL",     # Blackthorn House, St Pauls Square, Birmingham
}


def norm_pc(pc: str | None) -> str:
    s = re.sub(r"\s+", "", (pc or "").upper())
    return f"{s[:-3]} {s[-3:]}" if len(s) >= 5 else s


def is_virtual_office(pc: str | None, extra=()) -> bool:
    p = norm_pc(pc)
    return bool(p) and (p in VIRTUAL_OFFICE_POSTCODES or p in {norm_pc(x) for x in extra or ()})
