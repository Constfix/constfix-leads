"""Corporate (PECR) check by name, for firms whose site gives no usable company number (agent 12, 15 Dec: 319
'not confirmed corporate (PECR)' in 3 h). Ray's rule is unchanged: an ACTIVE corporate Companies House record,
exactly one, tied to the firm by the name with Ltd/Limited/LLP/PLC on its own site or its registered postcode on
its own site. What changed is which names are tried:
  - the finder's name as before, then the short name ('Acme Lettings | Letting Agents in Croydon' -> 'Acme
    Lettings') and the parts of a split name;
  - the legal name the site itself gives in a legal line: '(c) 2025 Acme Holdings Ltd', 'a trading name of Acme
    Holdings Limited', 'Acme Holdings Ltd, registered in England ...'.
Names are compared after rules.norm_name ('&' = 'and', Ltd = Limited, punctuation and 'The' ignored)."""
from __future__ import annotations

import re

from . import apis, fixflags, rules

SUFFIX = r"(?:Ltd\.?|Limited|LIMITED|LTD\.?|LLP|L\.L\.P\.?|PLC|plc|Plc|CIC)"
_W = r"[A-Z0-9][\w&'’.\-]*"
NAME = r"((?:" + _W + r"|&|and|of|the)(?:\s+(?:" + _W + r"|&|and|of|the)){0,6}?)"
# the name comes right after the legal wording: the whole name is the company's name
LEGAL_BEFORE = re.compile(
    r"(?:©|\(c\)|(?i:copyright))\s*(?:(?:19|20)\d\d(?:\s*[-–]\s*(?:(?:19|20)?\d\d|present))?\s*)?[,:]?\s*"
    + NAME + r"\s*,?\s+" + SUFFIX + r"(?![\w])"
    r"|(?i:trading (?:name|style) of|a trading division of|is operated by|operated by|t/a of)\s+(?:the\s+)?"
    + NAME + r"\s*,?\s+" + SUFFIX + r"(?![\w])")
# the name comes before the legal wording: only the last words are the name ('Contact Us Acme Lettings Ltd ...')
LEGAL_AFTER = re.compile(
    NAME + r"\s*,?\s+" + SUFFIX + r"(?![\w])\s*[,.]?\s*(?i:(?:is\s+)?(?:a\s+(?:private\s+)?(?:limited\s+)?company\s+)?"
    r"registered\s+in|registered\s+(?:office|no|number|company)|company\s+(?:no|number|reg)|"
    r"reg(?:istered|istration)?\.?\s*(?:no|number)|t/a\b|trading\s+as\b)")
THIRD_PARTY = re.compile(r"(?i)propertymark|ombudsman|redress|\barla\b|\bnaea\b|\brics\b|safeagent|\bukala\b|"
                         r"mydeposits|deposit protection|\btds\b|\bdps\b|reapit|rightmove|zoopla|onthemarket|"
                         r"wordpress|squarespace|\bwix\b|google|website|design|digital|media|web\b|hosting|"
                         r"insurance|underwrit|lloyds|bank|\bhmrc\b|companies house")
NOT_A_NAME = {"all", "rights", "reserved", "registered", "company", "office", "copyright", "contact", "us", "home",
              "menu", "privacy", "policy", "cookies", "terms", "sitemap", "tel", "email", "phone", "address"}


def legal_names(text: str) -> list[tuple[str, bool]]:
    """Company names the site gives in a legal line -> [(name without the suffix, anchored_before)]."""
    out: list[tuple[str, bool]] = []
    for rx, before in ((LEGAL_BEFORE, True), (LEGAL_AFTER, False)):
        for m in rx.finditer(text):
            name = next(g for g in m.groups() if g)
            name = re.sub(r"^(?:the|and|of|&)\s+", "", name.strip(" ,.-"), flags=re.I)
            if not name or THIRD_PARTY.search(name) or len(rules.norm_name(name)) < 2:
                continue
            if (name, before) not in out:
                out.append((name, before))
    return out


def _tails(name: str) -> list[str]:
    """'Contact Us Acme Lettings' -> ['contact us acme lettings', 'us acme lettings', 'acme lettings', 'lettings']"""
    words = rules.norm_name(name).split()
    tails = [" ".join(words[i:]) for i in range(len(words)) if words[i] not in NOT_A_NAME or i == 0]
    return [t for t in tails if not set(t.split()) <= rules.GENERIC_WORDS]


def _distinct(norm: str, firm_name: str, domains: set[str]) -> bool:
    """The legal name shares a word with the firm's name or domain that isn't a generic trade word."""
    own = set(rules.norm_name(firm_name).split()) | {d.split(".")[0] for d in domains}
    words = [w for w in norm.split() if w not in rules.GENERIC_WORDS and len(w) > 2]
    return any(w in own or any(w in d for d in own) for w in words)


def _named_on_site(name: str, *texts: str) -> bool:
    core = r"\W+".join(re.escape(w) for w in rules.norm_name(name).split())
    return bool(core) and any(re.search(r"\b" + core + r"\W*(?:ltd|limited|llp|plc)\b", t.lower()) for t in texts if t)


def candidates(firm_name: str, site) -> list[tuple[str, str]]:
    """-> [(name to search Companies House for, kind)] in order; kind 'name' needs suffix/postcode evidence,
    'legal' / 'legal_tail' come from a legal line on the site."""
    out = [(firm_name, "name")]
    if fixflags.ON["corp_name"]:
        from .check import short_firm
        parts = [short_firm(firm_name)] + re.split(r"\s+[|–—-]\s+|:\s", firm_name or "")
        out += [(p.strip(), "name") for p in parts if p and p.strip()]
        text = site.scan if fixflags.ON["sep_text"] else site.text
        out += [(n, "legal" if before else "legal_tail") for n, before in legal_names(text)]
    seen, uniq = set(), []
    for q, kind in out:
        k = rules.norm_name(q)
        if k and k not in seen:
            seen.add(k)
            uniq.append((q, kind))
    return uniq


def match(ctx, firm_name: str, site, max_searches: int = 4) -> tuple[list[dict], str]:
    """Active corporate Companies House records tied to this firm -> (records, how). Raises apis.APIError."""
    texts = (site.text, site.scan if fixflags.ON["sep_text"] else "")
    flat = " ".join(texts).replace(" ", "").upper()
    for q, kind in candidates(firm_name, site)[:max_searches]:
        good: dict[str, tuple[dict, str]] = {}
        tails = set(_tails(q)) if kind == "legal_tail" else {rules.norm_name(q)}
        for r in apis.ch_search(ctx, q):
            if not apis.is_corporate_record(r):
                continue
            rn = rules.norm_name(r["name"])
            if rn not in tails:
                continue
            if kind == "name":
                named = _named_on_site(q, *texts)
                pc = bool(r["postcode"]) and r["postcode"].replace(" ", "") in flat
                if named or pc:
                    good[r["number"]] = (r, "name + suffix on site" if named else "name + postcode")
            elif kind == "legal" or _distinct(rn, firm_name, site.domains) or (
                    r["postcode"] and r["postcode"].replace(" ", "") in flat):
                good[r["number"]] = (r, "legal name on site" + (" (trading name / copyright line)"
                                                                 if kind == "legal" else ""))
        if good:
            recs = [g[0] for g in good.values()]
            return recs, next(iter(good.values()))[1] if len(recs) == 1 else "several"
    return [], ""


def by_name(ctx, firm, site, out: dict, fail_reason: str) -> dict:
    """check._corporate's name step. Returns the corporate result or raises check.Reject(fail_reason)."""
    from .check import NOT_CORPORATE, Reject
    if fail_reason != NOT_CORPORATE and not fixflags.ON["corp_fallthrough"]:
        raise Reject(fail_reason)          # before 15 Dec: a number on the site that isn't active ended the check
    try:
        recs, how = match(ctx, firm["name"], site)
    except apis.APIError as e:
        raise Reject(f"{NOT_CORPORATE}: {e}, retry later")
    if len(recs) != 1:
        raise Reject(fail_reason if fail_reason != NOT_CORPORATE else
                     NOT_CORPORATE + (": several Companies House matches" if len(recs) > 1 else ""))
    r = recs[0]
    return {**out, "company_no": r["number"], "company_type": r["type"], "company_status": "active", "strong": False,
            "evidence": {"companies_house": r["name"], "match": how}, "ch_name": r["name"]}
