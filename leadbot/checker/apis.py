"""Official APIs for the checker: Companies House, DNS MX, MillionVerifier, Hunter.
Keys go in auth/params only. Errors are re-raised or logged by type name only (URLs can carry keys)."""
from __future__ import annotations

import dns.exception
import dns.resolver
import httpx

from ..db import norm_domain

CH_BASE = "https://api.company-information.service.gov.uk"
MV_URL = "https://api.millionverifier.com/api/v3/"
HUNTER_URL = "https://api.hunter.io/v2/domain-search"

# Corporate bodies for PECR (Companies House company_type values). Partnerships and 'other' are not on the list.
CORPORATE_TYPES = {
    "ltd", "plc", "old-public-company", "private-limited-guarant-nsc", "private-limited-guarant-nsc-limited-exemption",
    "private-limited-shares-section-30-exemption", "private-unlimited", "private-unlimited-nsc", "llp",
    "community-interest-company", "registered-society-non-jurisdictional", "industrial-and-provident-society",
    "charitable-incorporated-organisation", "scottish-charitable-incorporated-organisation", "royal-charter",
    "further-education-or-sixth-form-college-corporation", "uk-establishment", "oversea-company",
    "european-public-limited-liability-company-se", "united-kingdom-societas", "protected-cell-company",
    "assurance-company", "investment-company-with-variable-capital",
}
PUBLIC_SUFFIXES = (".gov.uk", ".nhs.uk", ".police.uk", ".mod.uk", ".parliament.uk", ".ac.uk", ".sch.uk")
MV_MAP = {"ok": "good", "catch_all": "catch_all", "unknown": "unknown", "error": "error",
          "disposable": "disposable", "invalid": "bad"}


class APIError(RuntimeError):
    pass


# ---------------------------------------------------------------- Companies House
def _ch_get(ctx, path: str, params: dict | None = None):
    key = ctx.settings.companies_house_key
    if not key:
        raise APIError("no Companies House key")
    from .. import ch_rate
    try:
        return ctx.fetcher.get_json(CH_BASE + path, params=params, auth=(key, ""))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return None
        if e.response.status_code == 429:                # STARTUP1: busy, not a verdict on the firm
            raise APIError(ch_rate.BUSY) from None
        raise APIError(f"Companies House HTTP {e.response.status_code}") from None
    except ch_rate.CHBusy:
        raise APIError(ch_rate.BUSY) from None
    except (httpx.HTTPError, ValueError) as e:
        raise APIError(f"Companies House {type(e).__name__}") from None


def _record(d: dict) -> dict:
    """Profile and search item have different field names."""
    addr = d.get("registered_office_address") or d.get("address") or {}
    return {"number": d.get("company_number"), "name": d.get("company_name") or d.get("title") or "",
            "type": d.get("type") or d.get("company_type"), "status": d.get("company_status"),
            "postcode": (addr.get("postal_code") or "").upper()}


_PROFILES: dict[str, tuple[float, dict | None]] = {}      # number -> (time, raw profile): one call per firm check
_PROFILE_TTL = 3600


def ch_profile_raw(ctx, number: str) -> dict | None:
    """The full Companies House company profile (accounts, confirmation statement, status detail, insolvency ...),
    remembered for an hour so the corporate and still-alive checks share one call."""
    import time
    hit = _PROFILES.get(number)
    if hit and time.time() - hit[0] < _PROFILE_TTL:
        return hit[1]
    d = _ch_get(ctx, f"/company/{number}")
    if len(_PROFILES) > 2000:
        _PROFILES.clear()
    _PROFILES[number] = (time.time(), d)
    return d


def ch_profile(ctx, number: str) -> dict | None:
    d = ch_profile_raw(ctx, number)
    return _record(d) if d else None


def cached_profile(number: str | None) -> dict | None:
    """The profile record this process already fetched in the last hour, else None - never a Companies House call
    (BLOCKLINE: the registered postcode for the agent link, after the corporate step)."""
    import time
    hit = _PROFILES.get(number or "")
    if hit and hit[1] and time.time() - hit[0] < _PROFILE_TTL:
        return _record(hit[1])
    return None


def ch_search(ctx, name: str) -> list[dict]:
    d = _ch_get(ctx, "/search/companies", {"q": name, "items_per_page": 20}) or {}
    return [_record(i) for i in d.get("items", [])]


def ch_officer_postcodes(ctx, number: str) -> set[str]:
    """Postcodes of the service addresses of the company's CURRENT officers at Companies House (resigned ones are
    left out). One call. ENH1: a CH-listed address for the 'name+domain+postcode' proof."""
    d = _ch_get(ctx, f"/company/{number}/officers", {"items_per_page": 50}) or {}
    return {((i.get("address") or {}).get("postal_code") or "").upper().strip()
            for i in d.get("items", []) or [] if not i.get("resigned_on")} - {""}


def is_corporate_record(rec: dict | None) -> bool:
    return bool(rec) and rec.get("status") == "active" and rec.get("type") in CORPORATE_TYPES


def is_public_body(domain: str) -> bool:
    return domain.endswith(PUBLIC_SUFFIXES)


# ---------------------------------------------------------------- MX
_MX: dict[str, bool | None] = {}


def mx_lookup(domain: str) -> bool | None:
    """True = MX records (not null MX); False = none; None = DNS trouble (unknown)."""
    if domain in _MX:
        return _MX[domain]
    try:
        ans = dns.resolver.resolve(domain, "MX", lifetime=8)
        ok: bool | None = any(str(r.exchange).strip(".") for r in ans)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        ok = False
    except dns.exception.DNSException:
        ok = None
    if ok is not None:
        _MX[domain] = ok
    return ok


# ---------------------------------------------------------------- MillionVerifier
def mv_verify(ctx, email: str) -> str | None:
    """-> good | catch_all | unknown | error | disposable | bad, or None when not checked (no key/budget/API down)."""
    key = ctx.settings.millionverifier_key
    if not key or not ctx.budget.can_spend("millionverifier"):
        return None
    try:
        d = ctx.fetcher.get_json(MV_URL, params={"api": key, "email": email, "timeout": 10})
    except (httpx.HTTPError, ValueError) as e:
        ctx.db.log_event("mv_error", source="checker", data={"error": type(e).__name__})
        return None
    if d.get("error") or d.get("result") not in MV_MAP:
        ctx.db.log_event("mv_error", source="checker", data={"error": "api answer without result"})
        return None
    ctx.budget.record("millionverifier", 1, note="checker")
    return MV_MAP[d["result"]]


# ---------------------------------------------------------------- Hunter (trial only)
def hunter_published(ctx, domain: str) -> list[dict]:
    """Only addresses Hunter found on a public page (source uri). Never its pattern guesses."""
    key = ctx.settings.hunter_key
    if not key or ctx.db.kv_get("hunter_trial") != "1" or not ctx.budget.can_spend("hunter"):
        return []
    try:
        d = ctx.fetcher.get_json(HUNTER_URL, params={"domain": domain, "api_key": key, "limit": 10})
    except (httpx.HTTPError, ValueError) as e:
        ctx.db.log_event("hunter_error", source="checker", data={"error": type(e).__name__})
        return []
    ctx.budget.record("hunter", 1, note="domain-search")
    out = []
    for e in (d.get("data") or {}).get("emails") or []:
        uris = [s.get("uri") for s in e.get("sources") or [] if s.get("uri")]
        email = (e.get("value") or "").lower()
        if not uris or not email.endswith("@" + domain):
            continue
        own = [u for u in uris if (norm_domain(u) or "") in (domain,) or (norm_domain(u) or "").endswith("." + domain)]
        out.append({"email": email, "source_url": (own or uris)[0], "own": bool(own),
                    "first_name": e.get("first_name"), "role": e.get("position")})
    return out
