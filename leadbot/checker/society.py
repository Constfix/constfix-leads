"""Registered societies, housing associations and co-ops: the registration-number proof (coordinator decision 16 Dec,
IMP6), the equivalent of the company-number proof for companies.

Companies House shows no address for registered societies / CIOs (live 16 Dec: 77 of 77), so the name check (exact
name + Ltd or the registered postcode on the site) can never tie a society's site to its record. A society, housing
association or co-op is accepted when ITS OWN SITE shows the number that ties it to the official record:
  1. its FCA Mutuals Register society number ('Registered Society No. 12345R', 'Co-operative and Community Benefit
     Society 7654', 'FCA Reg No 28120R'): 12345R = Companies House IP12345R, 7654 = RS007654; the record must be an
     active registered society at Companies House whose name is the firm's name (or written on the site);
  2. its Regulator of Social Housing registration number ('Registered Provider No. L1234', 'RSH 4811') next to the
     regulator's name, matching a row of the regulator's list (finder/rsh.py) whose name is exactly the firm's name
     (or written on the site); the list's corporate form must be a body corporate;
  3. a CIO: its Charity Commission number on the site, ONLY when the regulator's list holds the exact name as a
     charitable incorporated organisation (a registered provider). Plain almshouse / charity trusts stay out.
  4. (BLOCKB 16 Dec) a CIO on the Charity Commission register (finder/charities.py, loaded only while that source is
     on): the register lists THIS website for a charitable incorporated organisation whose name is the firm's name
     (or is written on its site). Trusts and unincorporated charities are never in that table.
Plus the exact name (above), and the area by the normal area check (unchanged, later in the checker). No number
shown = still 'not confirmed corporate', as before.
Read-only check on the crawl cache (diagnostics allowlist):
    python -m leadbot.checker.society --housing [--limit 60] [--ch-max 60]
"""
from __future__ import annotations

import argparse
import re
import sys

from . import apis, rules

SOC_CONTEXT = (r"(?:registered\s+society|co-?operative\s+and\s+community\s+benefit\s+societ(?:y|ies)(?:\s+act(?:\s+\d{4})?)?"
               r"|community\s+benefit\s+society|co-?operative\s+society|industrial\s+and\s+provident\s+societ(?:y|ies)"
               r"(?:\s+act(?:\s+\d{4})?)?|financial\s+conduct\s+authority|\bfca\b|mutuals?\s+public\s+register"
               r"|society\s+(?:registration\s+)?(?:no|number))")
# the context, then (within 70 characters, no sentence end) an optional label and the number
SOC_NO = re.compile(r"(?P<ctx>" + SOC_CONTEXT + r")(?P<gap>(?:[^.\n]|(?<=no)\.|(?<=reg)\.){0,70}?)(?<![a-z0-9])"
                    r"(?P<label>(?:(?:registration|registered|reg)\.?\s*)?(?:no\.?|number|num\.?)\s*[:.#\-]*\s*)?"
                    r"(?P<no>(?:ip\s?)?\d{3,6}\s?r|rs\s?\d{4,6}|\d{3,6})(?![a-z0-9])", re.I)
YEAR = re.compile(r"^(?:18|19|20)\d\d$")


def society_numbers(text: str) -> list[tuple[str, str]]:
    """Society numbers written on a page -> [(Companies House number, the words around it)]. 12345R -> IP12345R,
    RS007654 / a plain 7654 after a number label -> RS007654. A plain number needs 'No.' / 'number' before it and is
    never a year ('Societies Act 2014')."""
    out: list[tuple[str, str]] = []
    for m in SOC_NO.finditer(text or ""):
        raw = re.sub(r"\s", "", m.group("no")).upper()
        if raw.endswith("R"):
            digits = raw.removeprefix("IP")[:-1]
            no = "IP" + digits.zfill(5) + "R" if len(digits) <= 5 else None
        elif raw.startswith("RS"):
            no = "RS" + raw[2:].zfill(6)
        else:
            # a plain number: only after a society phrase (an FCA firm reference number is not a society's), with
            # 'No.' / 'number' before it or right after the phrase ('... Benefit Society 7654'), never a year
            society_words = not re.match(r"(?i)financial|fca|mutual", m.group("ctx"))
            close = not m.group("gap").strip(" :,-()")
            if not society_words or YEAR.match(raw) or not (m.group("label") or close):
                continue
            no = "RS" + raw.zfill(6)
        quote = " ".join(text[max(0, m.start() - 20):m.end() + 20].split())[:200]
        # an old society written without its R (21880 = IP21880R) is tried too
        extra = ["IP" + raw.zfill(5) + "R"] if raw.isdigit() and len(raw) <= 5 and no.startswith("RS") else []
        for n in [no] + extra:
            if n and n not in [o[0] for o in out]:
                out.append((n, quote))
    return out


def name_matches(official: str | None, firm_name: str | None, text: str) -> bool:
    """The official record's name (legal suffix aside) is the firm's name, or is written on the site."""
    want = rules.norm_name(official)
    if not want:
        return False
    if want in rules.name_variants(firm_name or ""):
        return True
    flat = " " + rules.norm_name(text[:200000]) + " "
    return f" {want} " in flat


def number_proof(ctx, firm, site) -> dict | None:
    """Rule 1: the FCA society number on the site, an active registered society at Companies House by that number,
    with the firm's name. None = not shown / not confirmed (the other checks go on; a Companies House error too)."""
    text = " ".join((site.text or "", getattr(site, "scan", "") or ""))
    found = society_numbers(text)
    if not found or not getattr(ctx.settings, "companies_house_key", None):
        return None
    for no, quote in found[:4]:
        try:
            rec = apis.ch_profile(ctx, no)
        except apis.APIError:
            return None
        if not apis.is_corporate_record(rec) or rec.get("type") not in (
                "registered-society-non-jurisdictional", "industrial-and-provident-society"):
            continue
        if not name_matches(rec.get("name"), firm["name"], text):
            continue
        return {"company_no": rec.get("number") or no, "company_type": rec.get("type"), "company_status": "active",
                "strong": True, "ch_name": rec.get("name"),
                "evidence": {"proof": "society number on the site", "society_no": no, "quote": quote,
                             "companies_house": rec.get("name")}}
    return None


def rsh_number_proof(ctx, firm, site) -> dict | None:
    """Rules 2 and 3 (the regulator's list must be loaded: job 'rsh')."""
    from ..finder import rsh
    if not rsh._table(ctx.db):
        return None
    text = " ".join((site.text or "", getattr(site, "scan", "") or ""))
    for no, quote in rsh.numbers_on(text):
        row = ctx.db.one("SELECT * FROM rsh_providers WHERE reg_no=?", (no,))
        if row is None or not name_matches(row["name"], firm["name"], text):
            continue
        typ = rsh.corporate_type(row["corporate_form"])
        if typ is None:
            return None                              # a plain charity / trust: not a body corporate
        return {"company_type": typ, "company_status": "active", "strong": True,
                "evidence": {"proof": "regulator registration number on the site", "rsh_no": no,
                             "register": "Regulator of Social Housing list of registered providers",
                             "provider": row["name"], "corporate_form": row["corporate_form"], "quote": quote}}
    st = getattr(site, "statements", {}) or {}
    if "charity" in st:                              # rule 3: a CIO that is a registered provider
        names = rules.name_variants(firm["name"] or "")
        for row in ctx.db.all("SELECT * FROM rsh_providers WHERE corporate_form LIKE '%incorporated organisation%'"):
            if rules.norm_name(row["name"]) in names or name_matches(row["name"], "", text):
                return {"company_type": "charitable-incorporated-organisation", "company_status": "active",
                        "strong": True,
                        "evidence": {"proof": "charity number on the site + the regulator's list (CIO)",
                                     "quote": st["charity"][0], "provider": row["name"], "rsh_no": row["reg_no"],
                                     "register": "Regulator of Social Housing list of registered providers"}}
    return None


def charity_register_proof(ctx, firm, site) -> dict | None:
    """Rule 4 (no network: the register table the charities source loaded)."""
    from ..finder import charities
    try:
        domain = firm["domain"]
    except (KeyError, IndexError, TypeError):
        domain = None
    return charities.cio_proof(ctx, firm, site, domain)


def prove(ctx, firm, site) -> dict | None:
    return rsh_number_proof(ctx, firm, site) or charity_register_proof(ctx, firm, site) or number_proof(ctx, firm, site)


# ---------------------------------------------------------------- read-only check on the crawl cache
def housing_rejects(db, limit: int) -> list:
    """Housing associations / co-ops / almshouses still 'not confirmed corporate' (the housing re-check's firms)."""
    from ..supply import HOUSING_NAME
    rows = db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason LIKE 'not confirmed corporate%' "
                  "AND COALESCE(source,'') NOT IN ('ch_bulk','companies_house') ORDER BY id")
    out = []
    for r in rows:
        listed = False
        try:
            from ..finder import rsh
            listed = bool(rsh._table(db) and db.one("SELECT 1 FROM rsh_providers WHERE name_norm=?",
                                                     (rsh.norm(re.sub(r"\([^)]*\)", " ", r["name"] or "")),)))
        except Exception:                            # noqa: BLE001
            pass
        if listed or HOUSING_NAME.search(f"{r['name'] or ''} {r['firm_type'] or ''}"):
            out.append(r)
    return out[:limit]


def main(argv: list[str] | None = None) -> int:
    from types import SimpleNamespace
    from ..tools.reject_sample import _setup, build_site
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.society",
                                 description="Read-only: would the registration-number proof confirm these firms?")
    ap.add_argument("--housing", action="store_true", help="the housing providers still 'not confirmed corporate'")
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--ch-max", type=int, default=60)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    a.ch = True
    db, fetcher, ctx, _places, _segs = _setup(a)
    ctx.settings = SimpleNamespace(companies_house_key="replay")
    rows = housing_rejects(db, max(1, min(a.limit, 200)))
    n_ok = 0
    for f in rows:
        site = build_site(fetcher, f)
        if site is None or not site.pages:
            print(f"#{f['id']} {f['name']}: no pages in the crawl cache")
            continue
        text = " ".join((site.text, site.scan))
        from ..finder import rsh
        soc = society_numbers(text)
        regs = rsh.numbers_on(text)
        res = prove(ctx, f, site)
        n_ok += 1 if res else 0
        print(f"#{f['id']} {f['name']} ({f['domain']}): society numbers {[s[0] for s in soc] or '-'}; regulator "
              f"numbers {[r[0] for r in regs] or '-'}; charity statement {'yes' if 'charity' in site.statements else 'no'}"
              f" -> {'CONFIRMED: ' + res['evidence']['proof'] + ' (' + str(res['company_type']) + ')' if res else 'not confirmed'}")
        for s in (soc + regs)[:2]:
            print(f"     '{s[1]}'")
    print(f"{n_ok} of {len(rows)} would be confirmed corporate by the registration-number proof "
          f"(Companies House look-ups used: {fetcher.ch_calls})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
