"""Are the bot's forms getting fewer automatic acknowledgements than the 8-10 Dec Edge batch *on the same kind of
website*? A read-only comparison by website platform (INV4, 15 Dec investigation).

    python -m leadbot.tools.cohort_platforms [--days 2] [--list] [--db PATH]

Two groups of form submissions:
  edge - the 8-10 Dec batch done by agents in Ray's real Edge on his home connection (data/seed/forms_used.csv:
         Sent, Probably sent, Filled for Ray, CAPTCHA for Ray). Who answered comes from a list built from sales@
         by hand (data/seed/edge_batch_responders.json: firm domains that mailed back within the batch).
  bot  - the server bot's form sends in the last --days days (messages: channel form, status sent). Answered =
         the form's proof was upgraded to 'email', or a reply row from that firm within 72 h of the send.

Each firm's website platform is read from the bot's own page cache (pages the checker already fetched). This
tool makes no network requests and opens the database read-only.

If the bot gets about the same rate as the Edge batch on each kind of platform, the low total is just which firms
were targeted (WordPress sites whose form builders send no acknowledgement by default). If the bot is clearly lower
on the same platforms, something in the bot's delivery is losing messages, and that needs the controlled test in
docs/investigation (never disguising the bot).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

RESPONDERS_FILE = "edge_batch_responders.json"   # in the seed folder (only data/seed ships in the image)
EDGE_STATUSES = ("Sent", "Probably sent (not confirmed)", "Filled - Ray to tick/submit", "Captcha - left for Ray")
ACK_WINDOW_H = 72

# (pattern on the page HTML, platform). First match wins, so specific platforms come before WordPress.
PROPTECH = (
    (r"homeflow", "Homeflow"), (r"estateapps", "EstateApps"), (r"agentplus", "Agent Plus"),
    (r"starberry", "Starberry"), (r"reapit", "Reapit"), (r"\bvebra\b|vebra\.|alto\.vebra|vebraalto", "Vebra / Alto"),
    (r"jupix", "Jupix"), (r"dezrez|rezi\.(?:cloud|io)", "Rezi / Dezrez"), (r"expertagent", "Expert Agent"),
    (r"acquaintcrm|acquaint\.co", "Acquaint"), (r"street\.co\.uk|streetagent", "Street"),
    (r"propertyhive", "Property Hive (WordPress)"), (r"gnomen", "Gnomen"), (r"10ninety", "10ninety"),
    (r"agentsmutual|agents mutual", "Agents' Mutual"), (r"spectre\.uk|spectresoftware", "Spectre"),
    (r"loop\.software|loopsoftware", "Loop"), (r"thatweb", "ThatWeb"), (r"eurolink", "Eurolink"),
)
HOSTED = (
    (r"static\.wixstatic|wix\.com|_wixcssimports|wix-bolt", "Wix"), (r"squarespace", "Squarespace"),
    (r"webflow", "Webflow"), (r"multiscreensite|dudaone|irp\.cdn-website", "Duda"),
    (r"img1\.wsimg\.com|godaddy", "GoDaddy"), (r"weebly", "Weebly"), (r"jimdo", "Jimdo"),
    (r"cdn\.shopify|shopify\.com", "Shopify"), (r"hs-scripts\.com|hubspot\.net/hub|hs-sites", "HubSpot CMS"),
)
FORM_TOOLS = (
    (r"wpcf7", "Contact Form 7"), (r"elementor-form", "Elementor"), (r"wpforms", "WPForms"),
    (r"gform_wrapper|gform_fields", "Gravity Forms"), (r"fluentform|ff-el-form", "Fluent Forms"),
    (r"nf-form-cont|ninja-forms", "Ninja Forms"), (r"frm_forms|formidable", "Formidable"),
    (r"forminator", "Forminator"), (r"everest-forms|evf-form", "Everest Forms"), (r"hsforms|hbspt\.forms", "HubSpot"),
    (r"jotform", "Jotform"), (r"typeform", "Typeform"), (r"formstack", "Formstack"), (r"cognitoforms", "Cognito"),
    (r"formspree", "Formspree"), (r"data-netlify", "Netlify"), (r"zoho(?:public)?\.(?:com|eu)/.{0,40}form", "Zoho"),
)
ANTISPAM = (
    (r"cleantalk|apbct|ct_checkjs", "CleanTalk"), (r"akismet", "Akismet"), (r"antispam-bee|antispam_bee", "Antispam Bee"),
    (r"challenges\.cloudflare\.com/turnstile", "Turnstile"), (r"hcaptcha", "hCaptcha"),
    (r"recaptcha/api\.js\?render=|grecaptcha\.execute", "reCAPTCHA v3 (invisible)"),
    (r"honeypot|ohnohoney|gform_validation_container|wpforms-field-hp|akismet-fields-container", "honeypot field"),
)
GROUPS = ("property platform", "hosted builder", "WordPress", "other site", "no cached page")


def _first(rules, low: str) -> str:
    for rx, name in rules:
        if re.search(rx, low):
            return name
    return ""


@dataclass
class Site:
    platform: str = ""
    group: str = "no cached page"
    form_tool: str = ""
    antispam: list[str] = field(default_factory=list)


def classify_html(html: str) -> Site:
    """Platform, coarse group, form tool and anti-spam signs from one or more pages' HTML."""
    if not html:
        return Site()
    low = html.lower()
    s = Site(form_tool=_first(FORM_TOOLS, low), antispam=[n for rx, n in ANTISPAM if re.search(rx, low)])
    p = _first(PROPTECH, low)
    if p:
        s.platform, s.group = p, "property platform"
        return s
    h = _first(HOSTED, low)
    if h:
        s.platform, s.group = h, "hosted builder"
        return s
    if "wp-content" in low or "wp-includes" in low or "wp-json" in low:
        s.platform, s.group = "WordPress", "WordPress"
        return s
    s.platform, s.group = "other", "other site"
    return s


def norm_domain(u: str | None) -> str:
    u = (u or "").strip().lower()
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    h = urlparse(u).hostname or ""
    return h[4:] if h.startswith("www.") else h


def candidate_urls(domain: str, *extra: str | None) -> list[str]:
    out = [e for e in extra if e]
    for scheme in ("https", "http"):
        for host in (domain, f"www.{domain}"):
            for path in ("/", "", "/contact", "/contact/", "/contact-us", "/contact-us/"):
                out.append(f"{scheme}://{host}{path}")
    return list(dict.fromkeys(out))


def cached_html(cache_dir: Path, urls: list[str], limit_pages: int = 3) -> str:
    """HTML from the bot's own page cache only (PoliteFetcher: sha256(url).json). No network."""
    parts = []
    for u in urls:
        p = cache_dir / (hashlib.sha256(u.encode()).hexdigest() + ".json")
        if p.exists():
            try:
                parts.append(json.loads(p.read_text()).get("text") or "")
            except (OSError, ValueError):
                continue
            if len(parts) >= limit_pages:
                break
    return "\n".join(parts)


def poisson_le(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0
    return min(1.0, sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k + 1)))


# ------------------------------------------------------------------ groups
def edge_cohort(seed_csv: Path, responders: dict) -> list[dict]:
    ack, anyr = set(responders.get("ack_subject", ())), set(responders.get("any_response", ()))
    out, seen = [], set()
    with open(seed_csv, newline="") as f:
        for r in csv.DictReader(f):
            if r.get("Status", "").strip() not in EDGE_STATUSES:
                continue
            d = norm_domain(r.get("Website"))
            if not d or d in seen:
                continue
            seen.add(d)
            out.append({"domain": d, "name": r.get("Firm", ""), "ack": d in ack, "any": d in anyr or d in ack,
                        "how": r["Status"].strip()})
    return out


def bot_cohort(db, days: float) -> list[dict]:
    rows = db.all("SELECT m.id, m.firm_id, m.sent_at, m.proof_level, f.domain, f.name, f.website, f.form_url "
                  "FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='sent' "
                  "AND m.sent_at >= datetime('now', ?) ORDER BY m.sent_at", (f"-{float(days)} days",))
    out = []
    for r in rows:
        reps = db.all("SELECT category FROM replies WHERE firm_id=? AND received_at >= ? AND received_at <= "
                      "datetime(?, ?)", (r["firm_id"], r["sent_at"], r["sent_at"], f"+{ACK_WINDOW_H} hours"))
        cats = [x["category"] for x in reps if x["category"] not in ("bounce", "newsletter")]
        ack = r["proof_level"] == "email" or any(c in ("autoack", "ooo") for c in cats)
        out.append({"domain": r["domain"] or norm_domain(r["website"]), "name": r["name"], "ack": ack,
                    "any": ack or bool(cats), "proof": r["proof_level"] or "", "website": r["website"],
                    "form_url": r["form_url"], "message_id": r["id"]})
    return out


def attach_sites(cohort: list[dict], db, cache_dir: Path) -> None:
    for c in cohort:
        extra = (c.get("website"), c.get("form_url"))
        if not c.get("website"):
            f = db.one("SELECT website, form_url FROM firms WHERE domain=?", (c["domain"],)) if c["domain"] else None
            extra = (f["website"], f["form_url"]) if f else ()
        c["site"] = classify_html(cached_html(cache_dir, candidate_urls(c["domain"], *extra)))


def compare(edge: list[dict], bot: list[dict]) -> dict:
    def tally(rows):
        t = defaultdict(lambda: Counter())
        for r in rows:
            g = r["site"].group
            t[g]["n"] += 1
            t[g]["ack"] += r["ack"]
            t[g]["any"] += r["any"]
        return t
    te, tb = tally(edge), tally(bot)
    expected, rows = 0.0, []
    all_edge_rate = (sum(r["ack"] for r in edge) / len(edge)) if edge else 0.0
    for g in GROUPS:
        e, b = te.get(g, Counter()), tb.get(g, Counter())
        rate = (e["ack"] / e["n"]) if e["n"] >= 10 else all_edge_rate      # thin cells borrow the overall rate
        exp_g = b["n"] * rate
        expected += exp_g
        rows.append({"group": g, "edge_n": e["n"], "edge_ack": e["ack"], "bot_n": b["n"], "bot_ack": b["ack"],
                     "rate_used": rate, "bot_expected": exp_g})
    obs = sum(r["ack"] for r in bot)
    return {"rows": rows, "bot_observed": obs, "bot_expected": expected, "p_value": poisson_le(obs, expected),
            "edge_rate": all_edge_rate}


def antispam_split(bot: list[dict]) -> list[tuple[str, int, int]]:
    c = defaultdict(lambda: [0, 0])
    for r in bot:
        for a in r["site"].antispam or ["none seen"]:
            c[a][0] += 1
            c[a][1] += r["ack"]
    return sorted(((k, v[0], v[1]) for k, v in c.items()), key=lambda x: -x[1])


def render(res: dict, edge: list[dict], bot: list[dict], show_list: bool) -> str:
    pct = lambda a, n: f"{a / n:.0%}" if n else "-"
    L = [f"Acknowledgement rate by website platform (8-10 Dec Edge batch vs the server bot, last sends)",
         f"{'platform group':20} {'Edge sends':>10} {'acks':>5} {'rate':>5} | {'bot sends':>9} {'acks':>5} {'rate':>5}"
         f" | bot acks expected at Edge rate"]
    for r in res["rows"]:
        L.append(f"{r['group']:20} {r['edge_n']:>10} {r['edge_ack']:>5} {pct(r['edge_ack'], r['edge_n']):>5} | "
                 f"{r['bot_n']:>9} {r['bot_ack']:>5} {pct(r['bot_ack'], r['bot_n']):>5} | {r['bot_expected']:.1f}")
    L.append(f"Bot acks: {res['bot_observed']} seen, {res['bot_expected']:.1f} expected for this platform mix "
             f"(chance of {res['bot_observed']} or fewer if the bot delivered like the Edge batch: "
             f"{res['p_value']:.2f})")
    verdict = ("bot clearly BELOW the Edge batch on the same platforms: look for lost submissions"
               if res["p_value"] < 0.05 else
               "in line with the Edge batch once platform mix is counted: the low total is mostly who we targeted")
    L.append("Reading: " + verdict)
    pl = Counter((r["site"].group, r["site"].platform) for r in bot)
    L.append("Bot sends by platform: " + ", ".join(f"{p or g} {n}" for (g, p), n in pl.most_common(12)))
    pe = Counter(r["site"].platform for r in edge if r["site"].group == "property platform")
    if pe:
        L.append("Edge batch property platforms: " + ", ".join(f"{p} {n}" for p, n in pe.most_common(10)))
    ft = Counter(r["site"].form_tool or "not seen" for r in bot)
    L.append("Bot sends by form tool (from cached pages): " + ", ".join(f"{k} {v}" for k, v in ft.most_common(10)))
    L.append("Bot sends by anti-spam sign on the page (sends, acks): " +
             ", ".join(f"{k} {n}/{a}" for k, n, a in antispam_split(bot)))
    if show_list:
        L.append("")
        for r in bot:
            s = r["site"]
            L.append(f"  #{r['message_id']:<5} {r['domain'][:34]:34} {s.platform or '-':22} {s.form_tool or '-':15} "
                     f"{'/'.join(s.antispam) or '-':28} proof={r['proof'] or '-':11} ack={'Y' if r['ack'] else '-'}")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.cohort_platforms",
                                 description="Read-only: bot vs 8-10 Dec Edge batch acknowledgement rates by platform.")
    ap.add_argument("--days", type=float, default=2, help="bot form sends from the last N days (default 2)")
    ap.add_argument("--list", action="store_true", help="also list every bot send with its platform")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    rf = Path(st.seed_dir) / RESPONDERS_FILE
    responders = json.loads(rf.read_text()) if rf.exists() else {}
    seed = Path(st.seed_dir) / "forms_used.csv"
    edge = edge_cohort(seed, responders) if seed.exists() else []
    bot = bot_cohort(db, a.days)
    attach_sites(edge, db, Path(st.cache_dir))
    attach_sites(bot, db, Path(st.cache_dir))
    print(render(compare(edge, bot), edge, bot, a.list))
    return 0


if __name__ == "__main__":
    sys.exit(main())
