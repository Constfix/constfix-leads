"""'Still alive' check (agent 6, Ray 16 Dec 02:18): "if it's a dead or forgotten company, why should we message them?
They should have some activity on their site or somewhere, so we know it's not a forgotten company."

Runs in the checker after the area and corporate (PECR) checks, and once per ACTIVITY_VERSION over verified firms that
nobody has contacted yet (sweep). Every rule gives a plain-English reason.

Dropped ("looks inactive: <why>"):
  - Companies House: a proposal to strike off, accounts overdue, confirmation statement overdue, insolvency history,
    dormant accounts (unless the company is under 18 months old);
  - website: an unfinished template / placeholder ("lorem ipsum" all over, "Just another WordPress site", sample
    pages, "Online enquiries are not available yet");
  - website stale (newest copyright year or dated content 3+ years old, or one leftover 'lorem ipsum') AND no other
    sign of life.
Dropped as not an English-language site (Ray: the Russian-language mlpropertyconsulting.co.uk): language().
Ranked low, not dropped: stale with another sign of life (x0.6); not updated for 2 years and no sign (x0.8).
Signs of life: a recent Companies House filing, a new company (< 18 months), dated news / listings from the last 12
months, a named current team, a Fixflo / Dwellant repair portal, a current ICO registration.

Switch: fixflags.ON["activity"]. Read-only report: python -m leadbot.checker.activity --report
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import apis, fixflags

ACTIVITY_VERSION = "1"          # bump to sweep the verified-but-not-contacted firms again
SWEEP_PER_RUN = 150
INACTIVE = "looks inactive"
NOT_ENGLISH = "site isn't in English"
STALE_YEARS = 3                 # newest date this many years back (or more): stale
OLD_YEARS = 2                   # this many: rank a little lower when nothing else shows life
NEW_COMPANY_MONTHS = 18

MONTHS = ("january|february|march|april|may|june|july|august|september|october|november|december|"
          "jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec")
_COPYRIGHT = re.compile(r"(?:©|&copy;|\(c\)|\bcopyright\b)\s*(?:[^\d\n]{0,25}?)((?:19|20)\d{2})"
                        r"(?:\s*(?:[-–—/]|to)\s*((?:19|20)\d{2}))?", re.I)
_DATED = re.compile(rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?(?:{MONTHS})\.?,?\s+((?:19|20)\d{{2}})\b"
                    r"|\b((?:19|20)\d{2})-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b"
                    r"|\b(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|1[0-2])/((?:19|20)\d{2})\b", re.I)
_PLACEHOLDER = re.compile(
    r"(?i)\bjust another wordpress site\b|\bwelcome to wordpress\. this is your first post\b|"
    r"\bthis is an example page\b|\bthis is (?:a|your) sample page\b|\bsample page\b.{0,80}\bsample page\b|"
    r"\b(?:your|add your|insert your) (?:content|text) (?:goes )?here\b|\bedit this (?:text|page) to\b|"
    r"\bdemo content\b|\btheme demo\b|"
    r"\b(?:online )?enquiries (?:are|is) not (?:yet )?(?:available|active|enabled)\b|"
    r"\bonline enquiries are not available yet\b|\b(?:this |the |our )?(?:contact |enquiry )?form is "
    r"(?:currently )?(?:not (?:yet )?(?:active|in use|available|working)|disabled)\b")
_THIN_PLACEHOLDER = re.compile(r"(?i)\b(?:website|site) (?:is )?(?:coming soon|under construction|launching soon)\b")
_LOREM = re.compile(r"(?i)\blorem ipsum\b")
_TEAM = re.compile(r"\b[A-Z][a-z]+(?:[-'][A-Z][a-z]+)? [A-Z][a-z]+(?:[-'][A-Z][a-z]+)?\b[ ,–—:-]{1,4}"
                   r"(?:\(?(?:Managing |Operations |Finance |Lettings |Property |Block |Senior |Associate )?"
                   r"(?:Director|Manager|Negotiator|Founder|Partner|Head of [A-Z][a-z]+|Administrator|"
                   r"Accounts Manager|Surveyor)\b)")
_NON_LATIN = re.compile(r"[Ͱ-ϿЀ-ԯ֐-׿؀-ۿऀ-ॿ฀-๿"
                        r"぀-ヿ㐀-鿿가-힯]")
_LETTER = re.compile(r"[^\W\d_]", re.U)
_WORD = re.compile(r"[a-zà-ÿąćęłńóśźżşţăîâșț']+", re.I)
EN_STOP = {"the", "and", "to", "of", "a", "in", "for", "we", "our", "you", "your", "with", "is", "are", "on", "at",
           "us", "from", "by", "or", "as", "be", "this", "that", "it", "all", "can", "will", "have", "has", "an",
           "more", "about", "contact", "property", "properties", "management", "lettings", "services", "home"}
FOREIGN_STOP = {"und", "der", "die", "das", "nicht", "ist", "le", "les", "des", "et", "est", "une", "pour", "avec",
                "el", "los", "las", "y", "con", "para", "una", "del", "il", "di", "che", "per", "della", "jest",
                "oraz", "nie", "się", "dla", "na", "w", "z", "pentru", "și", "este", "sau", "cu", "în", "dan",
                "yang", "dengan", "ve", "bir", "için", "ile"}


@dataclass
class Verdict:
    drop: bool = False
    factor: float = 1.0
    reason: str | None = None
    signs: list[str] = field(default_factory=list)
    newest_year: int | None = None
    ch: dict = field(default_factory=dict)

    def as_ev(self) -> dict:
        return {"signs": self.signs, "newest_year": self.newest_year, "factor": self.factor,
                **({"reason": self.reason} if self.reason else {}), **({"ch": self.ch} if self.ch else {})}


def enabled() -> bool:
    return bool(fixflags.ON.get("activity", True))


def _date(s: str | None) -> date | None:
    try:
        return datetime.strptime((s or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _months(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def _month_year(d: date) -> str:
    return d.strftime("%b %Y")


# ---------------------------------------------------------------- Companies House
def ch_signals(raw: dict | None, today: date) -> tuple[str | None, list[str], dict]:
    """(drop reason or None, signs of life, short facts for the event) from a Companies House company profile."""
    if not raw:
        return None, [], {}
    acc = raw.get("accounts") or {}
    cs = raw.get("confirmation_statement") or {}
    created = _date(raw.get("date_of_creation"))
    age_m = _months(created, today) if created else None
    last_acc = acc.get("last_accounts") or {}
    facts = {k: v for k, v in {"created": raw.get("date_of_creation"), "accounts_overdue": acc.get("overdue"),
                               "cs_overdue": cs.get("overdue"), "last_accounts_type": last_acc.get("type"),
                               "status_detail": raw.get("company_status_detail"),
                               # lead 16 Dec (R3 round 7): kept so pro_firms.py knows a law / accountancy firm by SIC
                               "sic": [str(c) for c in (raw.get("sic_codes") or []) if c][:4] or None,
                               }.items() if v not in (None, "")}
    detail = (raw.get("company_status_detail") or "").lower()
    if "strike-off" in detail or "strike off" in detail:
        return "Companies House shows a proposal to strike the company off", [], facts
    if raw.get("has_insolvency_history"):
        return "insolvency history at Companies House", [], facts
    if acc.get("overdue") is True:
        return "accounts overdue at Companies House", [], facts
    if cs.get("overdue") is True:
        return "confirmation statement overdue at Companies House", [], facts
    if (last_acc.get("type") or "").lower() == "dormant" and (age_m is None or age_m >= NEW_COMPANY_MONTHS):
        return "files dormant accounts at Companies House (not trading)", [], facts
    signs = []
    if age_m is not None and age_m < NEW_COMPANY_MONTHS:
        signs.append(f"new company (formed {_month_year(created)})")
    cs_last = _date(cs.get("last_made_up_to"))
    acc_last = _date(last_acc.get("made_up_to"))
    if cs_last and _months(cs_last, today) <= 14:
        signs.append(f"filed at Companies House ({_month_year(cs_last)})")
    elif acc_last and _months(acc_last, today) <= 21:
        signs.append(f"accounts filed at Companies House (to {_month_year(acc_last)})")
    return None, signs, facts


# ---------------------------------------------------------------- the website
def years(text: str, this_year: int) -> tuple[int | None, int | None]:
    """(newest copyright year, newest dated-content year) on the pages; years after this one are ignored."""
    cy = [int(y) for m in _COPYRIGHT.finditer(text) for y in m.groups() if y]
    dy = [int(y) for m in _DATED.finditer(text) for y in m.groups() if y]
    ok = lambda ys: max((y for y in ys if 1990 <= y <= this_year), default=None)      # noqa: E731
    return ok(cy), ok(dy)


def placeholder(site) -> str | None:
    """Why the site is an unfinished template / placeholder, or None."""
    text = "\n".join(p.text for p in site.pages)
    home = site.pages[0].text if site.pages else ""
    m = _PLACEHOLDER.search(text)
    if m:
        return f"the website is an unfinished template or switched off ('{m.group(0).strip()[:60]}')"
    if len(home) < 1500:
        m = _THIN_PLACEHOLDER.search(home)
        if m:
            return f"the website is a placeholder ('{m.group(0)}')"
    n = len(_LOREM.findall(text))
    if n >= 2 or (n and len(home) < 2500):
        return "the website is an unfinished template ('lorem ipsum' placeholder text)"
    return None


def language(site) -> str | None:
    """Reason if the site isn't in English (home + about pages), else None. Bilingual sites with plenty of English
    pass."""
    text = "\n".join(p.text for p in site.pages if p.kind in ("home", "about")) or \
        "\n".join(p.text for p in site.pages[:2])
    letters = _LETTER.findall(text)
    if len(letters) >= 200:
        foreign = len(_NON_LATIN.findall(text))
        if foreign / len(letters) > 0.3:
            return f"{NOT_ENGLISH} (mostly {_script_name(text)} script)"
    words = [w.lower() for w in _WORD.findall(text)]
    if len(words) >= 150:
        en = sum(w in EN_STOP for w in words) / len(words)
        fo = sum(w in FOREIGN_STOP for w in words) / len(words)
        if en < 0.06 and fo > en:
            return f"{NOT_ENGLISH} (its pages are in another language)"
    return None


def _script_name(text: str) -> str:
    if re.search(r"[Ѐ-ԯ]", text):
        return "Cyrillic"
    if re.search(r"[؀-ۿ]", text):
        return "Arabic"
    if re.search(r"[぀-ヿ㐀-鿿가-힯]", text):
        return "Asian"
    return "non-Latin"


def site_signals(site, today: date) -> tuple[str | None, dict]:
    """(drop reason or None, {'newest': year, 'age': years, 'unfinished': bool, 'signs': [...]})."""
    ph = placeholder(site)
    if ph:
        return ph, {}
    text = "\n".join(p.text for p in site.pages)
    cy, dy = years(text, today.year)
    newest = max((y for y in (cy, dy) if y), default=None)
    signs = []
    if dy and today.year - dy <= 1:
        signs.append(f"dated news or listings from {dy}")
    if _TEAM.search(text):
        signs.append("names its current team")
    if getattr(site, "portals", None):
        signs.append(f"runs a {' / '.join(sorted(n.title() for n in site.portals))} repair portal")
    return None, {"newest": newest, "age": (today.year - newest) if newest else None,
                  "unfinished": bool(_LOREM.search(text)), "signs": signs}


def ico_sign(ctx, firm, company_no: str | None) -> str | None:
    """A current ICO registration (agent 6's ico_orgs table, seen in a register load in the last 45 days)."""
    try:
        since = (ctx.now().date() - timedelta(days=45)).isoformat()
        if company_no and ctx.db.one("SELECT 1 FROM ico_orgs WHERE company_no=? AND last_seen>=?", (company_no, since)):
            return "current ICO registration"
        if ctx.db.one("SELECT 1 FROM ico_orgs WHERE firm_id=? AND last_seen>=?", (firm["id"], since)):
            return "current ICO registration"
    except Exception:                    # no ico_orgs table yet, or a firm row without an id
        return None
    return None


# ---------------------------------------------------------------- the verdict
def verdict(ctx, firm, site, company_no: str | None) -> Verdict:
    if not enabled():
        return Verdict()
    today = ctx.now().date() if hasattr(ctx, "now") else date.today()
    raw = None
    if company_no and getattr(ctx.settings, "companies_house_key", None):
        try:
            raw = apis.ch_profile_raw(ctx, company_no)
        except apis.APIError:
            raw = None                    # Companies House down: judge on the website alone, never reject for it
    drop, ch_signs, facts = ch_signals(raw, today)
    if drop:
        return Verdict(True, 0.0, f"{INACTIVE}: {drop}", [], None, facts)
    drop, ws = site_signals(site, today)
    if drop:
        return Verdict(True, 0.0, f"{INACTIVE}: {drop}", [], None, facts)
    signs = ch_signs + ws["signs"]
    ico = ico_sign(ctx, firm, company_no)
    if ico:
        signs.append(ico)
    newest, age = ws["newest"], ws["age"]
    stale = (age is not None and age >= STALE_YEARS)
    if stale or ws["unfinished"]:
        why = (f"website last updated around {newest}" if stale else "website still has template text")
        if not signs:
            return Verdict(True, 0.0, f"{INACTIVE}: {why} and no other sign of activity (no recent Companies House "
                                      "filing, news, listings or named team)", [], newest, facts)
        return Verdict(False, 0.6, f"{why}, but {signs[0]}", signs, newest, facts)
    if age is not None and age >= OLD_YEARS and not signs:
        return Verdict(False, 0.8, f"website not updated since {newest}", signs, newest, facts)
    return Verdict(False, 1.0, None, signs, newest, facts)


# ---------------------------------------------------------------- sweep of verified firms (once per version)
_NOT_ENGAGED = ("NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status NOT IN "
                "('blocked','failed','dry_run','skipped')) "
                "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id) "
                "AND NOT EXISTS (SELECT 1 FROM ray_queue q WHERE q.firm_id=f.id) "
                "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain) "
                "AND COALESCE(f.source,'') != 'forms_used'")


def candidates(ctx, after_id: int = 0, limit: int = SWEEP_PER_RUN) -> list:
    return ctx.db.all(f"SELECT f.* FROM firms f WHERE f.status='verified' AND f.id>? AND {_NOT_ENGAGED} "
                      "ORDER BY f.id LIMIT ?", (after_id, limit))


def sweep(ctx, apply: bool = True, limit: int = SWEEP_PER_RUN) -> dict | None:
    """One batch of the once-per-version sweep over verified firms nobody has contacted. Returns counts, or None when
    this version's sweep is already finished. Firms whose site doesn't load are left alone (the checker decides)."""
    if not enabled():
        return None
    done_key, cur_key = f"activity_sweep_done:{ACTIVITY_VERSION}", f"activity_sweep_cursor:{ACTIVITY_VERSION}"
    if ctx.db.kv_get(done_key):
        return None
    from .site import crawl
    after = int(ctx.db.kv_get(cur_key) or 0)
    rows = candidates(ctx, after, limit)
    out = {"looked": 0, "dropped": 0, "ranked_low": 0, "kept": 0, "relabelled": 0, "no_site": 0, "reasons": Counter()}
    last = after
    for f in rows:
        last = f["id"]
        out["looked"] += 1
        site = crawl(ctx.fetcher, f["website"], f["domain"] or "", name=f["name"])
        if not site.pages:
            out["no_site"] += 1
            continue
        reason = language(site) if enabled() else None
        from . import oddities                    # the weird-lead rules (installers, trainers, home care ...) too
        odd, odd_why, seg2, ft2 = oddities.judge(f["name"], site.strong, f["segment"], f["firm_type"])
        if not reason and odd == "reject":
            reason = odd_why
        if not reason:                            # BUG1: a firm whose business is abroad (GP Properties, Dublin)
            reason = oddities.abroad(site.strong, site.scan,
                                     list(site.postcodes or []) + ([f["postcode"]] if f["postcode"] else []))
        if odd == "relabel":
            out["relabelled"] += 1
            if apply:
                ctx.db.execute("UPDATE firms SET segment=?, firm_type=?, updated_at=datetime('now') WHERE id=? "
                               "AND status='verified'", (seg2, ft2, f["id"]))
                ctx.db.log_event("relabel", f["id"], "activity_sweep", {"why": odd_why})
        v = Verdict(True, 0.0, reason) if reason else verdict(ctx, f, site, f["company_no"])
        if v.drop:
            out["dropped"] += 1
            out["reasons"][short(v.reason)] += 1
            if apply:
                cur = ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') "
                                     f"WHERE id=? AND status='verified' AND id IN (SELECT f.id FROM firms f WHERE "
                                     f"f.id=? AND {_NOT_ENGAGED})", (v.reason, f["id"], f["id"]))
                if cur.rowcount:
                    ctx.db.log_event("rejected", f["id"], "activity_sweep", {"reason": v.reason, **v.as_ev()})
        elif v.factor < 1.0:
            out["ranked_low"] += 1
            if apply:
                ctx.db.execute("UPDATE firms SET score=ROUND(COALESCE(score,0)*?, 3), updated_at=datetime('now') "
                               "WHERE id=? AND status='verified'", (v.factor, f["id"]))
                ctx.db.log_event("activity_rank", f["id"], "activity_sweep", v.as_ev())
        else:
            out["kept"] += 1
    if apply:
        ctx.db.kv_set(cur_key, str(last))
        if len(rows) < limit:
            ctx.db.kv_set(done_key, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
    out["reasons"] = dict(out["reasons"].most_common(6))
    if apply and out["looked"]:
        ctx.db.log_event("activity_sweep", source="checker", data=out)
    return out


# ---------------------------------------------------------------- reporting
def short(reason: str | None) -> str:
    r = (reason or "").split(": ", 1)[-1] if (reason or "").startswith(INACTIVE) else (reason or "")
    r = re.sub(r"\s*\(.*", "", r)
    r = re.sub(r" around \d{4}.*| since \d{4}.*", "", r)
    return r[:60]


def today_counts(ctx, since_utc: str) -> tuple[int, Counter]:
    return count_rows(ctx.db.all("SELECT data FROM events WHERE type='rejected' AND ts>=?", (since_utc,)))


def _odd_reasons() -> set[str]:
    from .oddities import RULES
    return {str(r[5]) for r in RULES if r[4] == "reject"}


ODD_REASONS = _odd_reasons()


def count_rows(rows) -> tuple[int, Counter]:
    """(how many, reasons) among 'rejected' event rows (dicts / sqlite rows with a 'data' JSON column)."""
    c = Counter()
    for r in rows:
        try:
            why = (json.loads(r["data"] or "{}") or {}).get("reason") or ""
        except ValueError:
            continue
        if why.startswith(INACTIVE) or why.startswith(NOT_ENGLISH):
            c[short(why) if why.startswith(INACTIVE) else "not in English"] += 1
        elif why in ODD_REASONS:
            c[why.split(" (")[0].split(":")[0]] += 1
    return sum(c.values()), c


def report_line(ctx, since_utc: str) -> str | None:
    n, c = today_counts(ctx, since_utc)
    if not n:
        return None
    return f"🪦 Dropped as inactive or not a fit today: {n} (" + ", ".join(f"{k} {v}" for k, v in c.most_common(3)) + ")"


def _utc(d: datetime) -> str:
    if d.tzinfo is not None:
        d = d.astimezone(timezone.utc)
    return d.strftime("%Y-%m-%d %H:%M:%S")


def report(ctx) -> str:
    now = ctx.now()
    day, week = _utc(now - timedelta(days=1)), _utc(now - timedelta(days=7))
    n1, c1 = today_counts(ctx, day)
    n7, c7 = today_counts(ctx, week)
    lines = [f"Still-alive check (version {ACTIVITY_VERSION}, {'on' if enabled() else 'OFF'})",
             f"Dropped in the last 24 h: {n1}" + (" - " + ", ".join(f"{k} {v}" for k, v in c1.most_common(6)) if n1
                                                 else ""),
             f"Dropped in the last 7 days: {n7}" + (" - " + ", ".join(f"{k} {v}" for k, v in c7.most_common(8))
                                                   if n7 else "")]
    low = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='activity_rank' AND ts>=?", (week,), 0)
    lines.append(f"Ranked lower (stale but alive) in the last 7 days: {low}")
    done = ctx.db.kv_get(f"activity_sweep_done:{ACTIVITY_VERSION}")
    cur = ctx.db.kv_get(f"activity_sweep_cursor:{ACTIVITY_VERSION}")
    left = ctx.db.scalar(f"SELECT COUNT(*) FROM firms f WHERE f.status='verified' AND f.id>? AND {_NOT_ENGAGED}",
                         (int(cur or 0),), 0)
    lines.append(f"Sweep of verified firms nobody has contacted: " + (f"finished {done}" if done else
                                                                      f"{left} still to look at"))
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Still-alive check: read-only report.")
    ap.add_argument("--report", action="store_true", help="counts and reasons (read-only; the default)")
    ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context()))


if __name__ == "__main__":
    main()
