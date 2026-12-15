"""Free website lookup for a named firm (e.g. from Companies House): try the obvious domain names, keep only those
that exist in DNS, then accept a site only if its own homepage clearly names this firm (company number, or the full
name). No paid search used. The checker still does the strict corporate check afterwards."""
from __future__ import annotations

import re

import dns.exception
import dns.resolver

from .store import homepage, name_tokens, site_blocked

GENERIC = {"property", "properties", "management", "managing", "estates", "estate", "lettings", "letting",
           "services", "residential", "london", "block", "agents", "agent", "homes", "solutions", "uk", "and",
           "group", "company", "holdings", "the", "of", "co"}
TLDS = (".co.uk", ".com", ".london", ".uk", ".org.uk")


def _resolves(host: str) -> bool:
    try:
        dns.resolver.resolve(host, "A", lifetime=5)
        return True
    except dns.exception.DNSException:
        return False


def candidates(name: str) -> list[str]:
    """Likely domains, most likely first: every label on .co.uk, then .com, then the rest."""
    clean = re.sub(r"(?i)\b(limited|ltd|llp|plc|cic)\b\.?", " ", name)
    toks = [t for t in name_tokens(clean) if t != "and"]
    if not toks:
        return []
    no_the = [t for t in toks if t != "the"]
    distinct = [t for t in toks if t not in GENERIC]
    labels: list[str] = []
    for lab in ("".join(no_the), "-".join(no_the), "".join(distinct),
                "".join(distinct[:2]) if len(distinct) >= 3 else "", "".join(toks)):
        if lab and lab not in labels and len(lab.replace("-", "")) >= 5:   # the homepage must still name the firm
            labels.append(lab)
    return [lab + tld for tld in TLDS for lab in labels[:3]][:10]      # keep it quick: at most 10 guesses


def _names_firm(text: str, name: str, company_no: str | None, postcode: str | None) -> bool:
    low = " ".join(re.sub(r"<[^>]+>", " ", text or "").lower().split())
    if company_no and re.search(r"\b0*" + re.escape(company_no.lstrip("0")) + r"\b", low):
        return True
    clean = " ".join(re.sub(r"(?i)\b(limited|ltd|llp|plc|cic)\b\.?", " ", name).lower().replace("&", "and").split())
    clean = re.sub(r"[^a-z0-9 ]", "", clean)
    low_n = re.sub(r"[^a-z0-9 ]", "", low.replace("&", "and"))
    if len(clean) >= 6 and clean in low_n:
        return True
    return bool(postcode) and postcode.lower().replace(" ", "") in low.replace(" ", "") and \
        all(t in low_n for t in name_tokens(clean) if t not in GENERIC)


def guess_website(ctx, name: str, company_no: str | None = None, postcode: str | None = None) -> str | None:
    tried = 0
    for dom in candidates(name):
        if site_blocked(dom):
            continue
        host = None
        for h in (dom, "www." + dom):
            if _resolves(h):
                host = h
                break
        if not host:
            continue
        tried += 1
        page = ctx.fetcher.get(f"https://{host}/")
        if not page.ok:
            page = ctx.fetcher.get(f"http://{host}/")
        if page.ok and _names_firm(page.text, name, company_no, postcode):
            final = homepage(page.final_url) or f"https://{host}/"
            ctx.db.log_event("website_guessed", source="guess", data={"name": name, "site": final})
            return final
        if tried >= 3:
            break
    return None
