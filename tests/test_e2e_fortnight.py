"""Agent 8: a simulated fortnight, end to end, offline.

Discovery (OpenStreetMap, fake Overpass) -> checker (form-first; fake Companies House) -> forms lane (real Playwright
against local fake websites, live mode) -> automatic acknowledgements and real replies arriving at sales@ (fake
Gmail IMAP/SMTP) -> an approval crosses a firm off -> Ray's /stop -> day-14 rotation to the right firms only.

The fake clock runs Mon 30 Nov -> Tue 15 Dec 2026 (before the real 'now', so SQLite datetime('now') windows behave
as 'long ago'). The fake firm sites are answered inside Chromium (Playwright request routing, one shared browser)
and the crawler's httpx client gets the same pages through a MockTransport: no network, no ports, so it also runs
while another test run is going.

Invariants checked: dry run never submits; no CAPTCHA form is ever submitted; no client/excluded firm is ever
contacted; nobody gets two forms within 14 days; a crash right after the click never causes a second submit; the
250-a-day forms cap and the email caps hold; rotation reaches exactly the firms still in play, with wording that
admits the earlier contact. Prints a short day-by-day table (run with -s to see it).
The sales address is read from config/limits.yaml (identity.reply_to); the test inbox is a made-up one."""
from __future__ import annotations

import email
import imaplib
import json
import os
import re
import smtplib
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from leadbot.checker import apis, check_firm, gate
from leadbot.config import Mailbox
from leadbot.context import UK
from leadbot.http import PoliteFetcher



FIX = Path(__file__).parent / "fixtures" / "forms"
CFG = {"sales": "", "seed": "spamcheck-seed" + "@" + "inbox.test"}
START = datetime(2026, 11, 30, 8, 0, tzinfo=UK)                     # Monday

# ------------------------------------------------------------------ the fake world
# domain -> (company name, company number, postcode, kind)
FIRMS = {
    "alpha-blocks.test": ("Alpha Block Management Ltd", "07100001", "E8 1AA", "plain"),        # auto-ack only
    "bravo-lettings.test": ("Bravo Block Management Ltd", "07100002", "N1 2AB", "plain"),     # real reply (certs)
    "charlie-estates.test": ("Charlie Block Management Ltd", "07100003", "SE1 3CD", "captcha"),  # static reCAPTCHA
    "delta-property.test": ("Delta Block Management Ltd", "07100004", "E2 4EF", "plain"),     # approves us
    "echo-management.test": ("Echo Block Management Ltd", "07100005", "E3 5GH", "plain"),     # Ray /stop
    "foxtrot-blocks.test": ("Foxtrot Block Management Ltd", "07100006", "N16 6JK", "plain"),  # auto-ack (noreply)
    "golf-residential.test": ("Golf Block Management Ltd", "07100007", "W2 7LM", "plain"),    # a client: never
    "hotel-crash.test": ("Hotel Block Management Ltd", "07100008", "E9 8NP", "plain"),        # crash after click
    "india-blocks.test": ("India Block Management Ltd", "07100009", "SW9 9QR", "email_only"), # email channel
    "lima-blocks.test": ("Lima Block Management Ltd", "07100010", "E5 1ST", "latecaptcha"),   # CAPTCHA added later
    "november-blocks.test": ("November Block Management Ltd", "07100013", "E10 5AA", "consent"),  # privacy tick box
    "oscar-blocks.test": ("Oscar Block Management Ltd", "07100014", "E11 1AA", "shortbox"),   # 380-char message box
    "papa-blocks.test": ("Papa Block Management Ltd", "07100015", "E15 1AA", "plain"),        # head office ...
    "papa-lettings.test": ("Papa Lettings", "07100015", "E15 1AA", "branch"),                # ... and its branch
    "quebec-blocks.test": ("Quebec Block Management Ltd", "07100016", "E17 1AA", "unconfirmed"),  # no confirmation
    "romeo-blocks.test": ("Romeo Block Management Ltd", "07100017", "N4 1AA", "plain"),       # CRM auto-ack
    "tango-blocks.test": ("Tango Block Management Ltd", "07100020", "N5 1AA", "plain"),       # Ray emailed them
    "victor-blocks.test": ("Victor Block Management Ltd", "07100021", "N6 1AA", "email_only"),  # Ray emailed them
    "whiskey-blocks.test": ("Whiskey Block Management Ltd", "07100022", "N7 1AA", "plain"),   # Ray: /approved
    "xray-blocks.test": ("Xray Block Management Ltd", "07100023", "N8 1AA", "plain"),         # owned by a client
}
RAY_EMAILED = ("tango-blocks.test", "victor-blocks.test")       # from sales@ himself, 5 days before day 1
OWNERS = {"07100023": [{"kind": "corporate-entity-person-with-significant-control", "name": "MAYFORDS LIMITED",
                        "identification": {"registration_number": "04999999"}}]}      # Mayfords: never cold
LATER = {   # found on day 3 by another source
    "juliet-blocks.test": ("Juliet Block Management Ltd", "07100011", "E1 1UV", "plain"),
    "kilo-blocks.test": ("Kilo Block Management Ltd", "07100012", "E1 2WX", "plain"),
}
BULK_SITE = "mikeblockmanagement.co.uk"          # only reachable by guessing it from the Companies House name
BULK = {BULK_SITE: ("Mike Block Management Ltd", "07100018", "E14 5AB", "plain")}
ALL = {**FIRMS, **LATER, **BULK}
REG: dict = dict(ALL)                            # the sites the fake web serves (the load test swaps in its own)
CLIENT = "golf-residential.test"
BULK_DATE = "2026-11-01"
BULK_ZIP_URL = f"https://download.companieshouse.gov.uk/BasicCompanyData-{BULK_DATE}-part1_1.zip"


def ch_record(num: str) -> dict | None:
    for name, n, pc, k in REG.values():
        if n == num and k != "branch":
            return {"company_name": name.upper(), "company_number": n, "company_status": "active", "type": "ltd",
                    "registered_office_address": {"postal_code": pc}}
    return None


def bulk_zip() -> bytes:
    """A tiny Free Company Data Product part: one company we want, and rows the filter must drop."""
    import csv
    import io
    import zipfile
    cols = ["CompanyName", " CompanyNumber", "RegAddress.CareOf", "RegAddress.AddressLine1", "RegAddress.PostTown",
            "RegAddress.PostCode", "CompanyCategory", "CompanyStatus", "IncorporationDate",
            "SICCode.SicText_1", "SICCode.SicText_2", "SICCode.SicText_3", "SICCode.SicText_4"]
    rows = [["MIKE BLOCK MANAGEMENT LTD", "07100018", "", "1 Dock Road", "LONDON", "E14 5AB", "Private Limited Company",
             "Active", "01/02/2015", "68320 - Management of real estate on a fee or contract basis", "", "", ""],
            ["ZULU FISH BAR LTD", "07999991", "", "2 High St", "LONDON", "E1 1AA", "Private Limited Company",
             "Active", "01/02/2015", "56101 - Licensed restaurants", "", "", ""],
            ["YANKEE PROPERTY MANAGEMENT LTD", "07999992", "", "3 Low St", "LEEDS", "LS1 1AA", "Private Limited Company",
             "Active", "01/02/2015", "68320 - Management of real estate on a fee or contract basis", "", "", ""],
            ["XRAY BLOCK MANAGEMENT LTD", "07999993", "", "4 Mid St", "LONDON", "N1 1AA", "Private Limited Company",
             "Dissolved", "01/02/2015", "68320 - Management of real estate on a fee or contract basis", "", "", ""]]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    w.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr(f"BasicCompanyData-{BULK_DATE}-part1_1.csv", buf.getvalue())
    return out.getvalue()


FORM = """<form id="contact" action="/submit" method="post">
  <p><label for="n">Your name *</label><input id="n" name="your-name" required></p>
  <p><label for="c">Company</label><input id="c" name="company"></p>
  <p><label for="e">Email *</label><input id="e" type="email" name="your-email" required></p>
  <p><label for="p">Phone</label><input id="p" type="tel" name="phone"></p>
  <p><label for="m">Message *</label><textarea id="m" name="message" required></textarea></p>
  <button type="submit">Send</button>
</form>"""
CONSENT = ('<p><label><input type="checkbox" name="privacy" required> I agree to the privacy policy and to my '
           'details being used to reply to my enquiry *</label></p>'
           '<p><label><input type="checkbox" name="news"> Send me news and special offers</label></p>')
RECAPTCHA = ('<script src="https://www.google.com/recaptcha/api.js" async defer></script>'
             '<div class="g-recaptcha" data-sitekey="6Lc_fake"></div>')
# Loaded from an external file the crawler never reads: the CAPTCHA only shows up in the live page.
LATE = '<script src="/assets/site.js"></script>'
SITE_JS = """document.getElementById('n').addEventListener('focus', () => {
  const k = 'grec' + 'aptcha'; if (window[k]) return; window[k] = {ready: () => {}};
  const d = document.createElement('div'); d.className = 'g-re' + 'captcha'; d.setAttribute('data-sitekey', 'x');
  document.getElementById('contact').appendChild(d);
  const s = document.createElement('script'); s.src = '/re' + 'captcha/api.js?render=explicit';
  document.head.appendChild(s); });"""
SHORTBOX = 380


def phone_of(num: str) -> str:
    """Each company its own number (a shared number links firms into one group, e.g. a client's)."""
    return f"020 7{num[-3:]} {num[-4:]}"


def contact_html(kind: str, domain: str) -> str:
    office = "office" + "@" + domain
    mail = f'<p>Email <a href="mailto:{office}">{office}</a></p>'
    if kind == "email_only":
        return f"<html><body><h2>Contact us</h2>{mail}<p>Call us on {phone_of(REG[domain][1])}.</p></body></html>"
    if kind == "captcha":
        return (f"<html><head>{RECAPTCHA}</head><body><h2>Contact us</h2>"
                f"{FORM.replace('<button', RECAPTCHA + '<button')}</body></html>")
    if kind == "latecaptcha":
        return f"<html><body><h2>Contact us</h2>{FORM}{LATE}</body></html>"
    if kind == "consent":
        return f"<html><body><h2>Contact us</h2>{FORM.replace('<button', CONSENT + '<button')}</body></html>"
    if kind == "shortbox":
        return (f"<html><body><h2>Contact us</h2>"
                f"{FORM.replace('name=\"message\" required', f'name=\"message\" maxlength=\"{SHORTBOX}\" required')}"
                f"</body></html>")
    return f"<html><body><h2>Contact us</h2>{FORM}</body></html>"


def pages(domain: str) -> dict[str, str]:
    name, num, pc, kind = REG[domain]
    short = name.replace(" Ltd", "")
    if kind == "branch":                     # a trading name of a company we already have under another domain
        name = f"{name} is a trading name of " + next(v[0] for v in REG.values() if v[1] == num and v[3] != "branch")
    home = f"""<html><head><title>{short} | Block managers in London</title>
<meta name="description" content="Independent block management and RTM managing agent in London."></head>
<body><nav><a href="/about-us">About us</a> <a href="/contact-us">Contact</a></nav>
<h1>Block management for leaseholders</h1>
<p>We look after residents' management companies across Hackney and Islington.</p>
<p>Founded in 1998, we now manage <b>140 blocks</b> across Hackney, Islington and Haringey.</p>
<footer><p>{name}. Registered in England and Wales No. {num}.
Registered office: 10 Mare Street, London {pc}.</p><p>Tel: {phone_of(num)}</p></footer></body></html>"""
    about = "<html><body><h2>About us</h2><p>Our team of 12 property managers handles service charges.</p></body></html>"
    return {"/": home, "/about-us": about, "/contact-us": contact_html(kind, domain),
            "/thanks.html": (FIX / "thanks.html").read_text(),
            "/robots.txt": "User-agent: *\nAllow: /\n"}


class World:
    def __init__(self):
        self.posts: list[tuple[int, str, dict]] = []      # (sim day, host, form data)
        self.day = 0
        self.overpass_served = False
        self.captcha_live = False
        self.flaky_days: set = set()


W = World()
SIM = {"now": START}


def respond(method: str, host: str, path: str, body: str = "") -> tuple[int, str, str]:
    """What a fake firm site answers: (status, content type, body). POSTs are recorded in W.posts."""
    host = host.lower().removeprefix("www.")
    if host not in REG:
        return 404, "text/plain", "no such site"
    if method == "POST":
        data = parse_qs(body or "")
        W.posts.append((W.day, host, {k: v[0] for k, v in data.items()}))
        if REG[host][3] == "unconfirmed":           # a fresh empty form, no 'thank you', no error
            return 200, "text/html", pages(host)["/contact-us"]
        return 200, "text/html", pages(host)["/thanks.html"]
    if REG[host][3] == "flaky" and W.day in W.flaky_days:       # the site is down today
        return 503, "text/html", "<h1>Service Unavailable</h1>"
    if path == "/assets/site.js":                   # the site adds a CAPTCHA after we checked it
        return 200, "application/javascript", SITE_JS if W.captcha_live else "/* nothing yet */"
    if path.startswith("/recaptcha/api.js"):
        return 200, "application/javascript", "window.grecaptcha = window.grecaptcha || {ready(){}};"
    p = pages(host).get(path)
    return (200, "text/html", p) if p else (404, "text/plain", "not found")


def _router(route, request):
    """Playwright: every request from the page is answered here (no network, no ports, no certificates)."""
    from urllib.parse import urlparse
    u = urlparse(request.url)
    if u.scheme not in ("http", "https") or (u.hostname or "").removeprefix("www.") not in REG:
        return route.abort()
    code, ctype, body = respond(request.method, u.hostname or "", u.path or "/", request.post_data or "")
    route.fulfill(status=code, content_type=ctype, body=body)


def fetch_handler(req: httpx.Request) -> httpx.Response:
    host, path = req.url.host, req.url.path
    if host == "api.company-information.service.gov.uk":
        if path.startswith("/company/"):
            bits = path.rstrip("/").split("/")
            if len(bits) == 4 and bits[3] == "persons-with-significant-control":
                return httpx.Response(200, json={"items": OWNERS.get(bits[2], [])})
            if len(bits) == 4 and bits[3] == "officers":
                return httpx.Response(200, json={"items": []})
            d = ch_record(bits[2]) if len(bits) == 3 else None
            return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
        q = (req.url.params.get("q") or "").lower()
        items = [{"title": name.upper(), "company_number": n, "company_status": "active", "company_type": "ltd",
                  "address": {"postal_code": pc}}
                 for name, n, pc, _k in REG.values() if q and q.split()[0] in name.lower()]
        return httpx.Response(200, json={"items": items})
    if host == "download.companieshouse.gov.uk":
        if path.endswith("en_output.html"):
            return httpx.Response(200, html=f'<a href="BasicCompanyData-{BULK_DATE}-part1_1.zip">part 1 of 1</a>')
        if path.endswith(".zip"):
            return httpx.Response(200, content=bulk_zip(), headers={"content-type": "application/zip"})
    if "overpass" in host:
        if path.endswith("/api/status"):
            return httpx.Response(200, text="Connected as: 1\nRate limit: 2\n2 slots available now.\n")
        els = []
        if not W.overpass_served:
            W.overpass_served = True
            els = [{"type": "node", "id": i, "tags": {"name": name.replace(" Ltd", ""), "office": "property_management",
                                                      "website": f"http://{dom}", "addr:postcode": pc}}
                   for i, (dom, (name, _n, pc, _k)) in enumerate(FIRMS.items(), 1)]
        return httpx.Response(200, json={"elements": els}, headers={"content-type": "application/json"})
    dom = host.removeprefix("www.")
    if dom in REG:
        p = pages(dom).get(path)
        return httpx.Response(200, html=p) if p else httpx.Response(404, text="not found")
    if host in PORTAL_HOSTS:                     # supplier-portal pages answer (the monthly check)
        return httpx.Response(200, text="User-agent: *\nAllow: /\n") if path == "/robots.txt" else \
            httpx.Response(200, html="<html><body><h1>Supplier registration</h1></body></html>")
    return httpx.Response(404, text="offline test")


def _portal_hosts() -> set[str]:
    from urllib.parse import urlparse
    from leadbot.portals import PORTALS
    return {urlparse(p.check_url or p.url).hostname for p in PORTALS}


PORTAL_HOSTS = _portal_hosts()


# ------------------------------------------------------------------ fake Gmail (IMAP + SMTP)
class Mail:
    """accounts[address][folder] = [(uid, raw bytes, meta)]; meta = {from, to, cc, subject, date}."""
    accounts: dict = {}

    @classmethod
    def add(cls, account: str, raw: bytes, folder: str = "INBOX"):
        box = cls.accounts.setdefault(account, {}).setdefault(folder, [])
        msg = email.message_from_bytes(raw, policy=policy.default)
        meta = {k: str(msg.get(k, "")).lower() for k in ("from", "to", "cc", "subject")}
        try:                                        # Gmail dates a message by its Date header
            from email.utils import parsedate_to_datetime
            meta["date"] = parsedate_to_datetime(str(msg["Date"])) if msg["Date"] else SIM["now"]
        except (TypeError, ValueError):
            meta["date"] = SIM["now"]
        box.append((max([u for u, _r, _m in box] or [0]) + 1, raw, meta))


ALL_MAIL = "[Gmail]/All Mail"


def _tokens(q: str) -> list[str]:
    q = re.sub(r"(-?)(\w+):\(([^)]*)\)", lambda m: m.group(1) + "(" + " OR ".join(
        f"{m.group(2)}:{w}" for w in m.group(3).split() if w != "OR") + ")", q)
    return re.findall(r"\(|\)|-(?=[\w(])|[^\s()]+", q)


def _match(tokens: list[str], meta: dict, me: str) -> bool:
    """A small Gmail search evaluator: field:value atoms, '-' negation, (groups), OR (binds tighter than AND)."""
    pos = [0]

    def atom(t: str) -> bool:
        if ":" not in t:
            return t.lower() in " ".join(meta[k] for k in ("from", "to", "cc", "subject"))
        field, val = t.split(":", 1)
        val = val.lower()
        if field == "newer_than":
            return meta["date"] >= SIM["now"] - timedelta(days=int(val.rstrip("d")))
        if field in ("from", "to", "cc", "bcc"):
            hay = meta.get(field, "") if field != "bcc" else ""
            return me in hay if val == "me" else val in hay
        if field == "subject":
            return val in meta["subject"]
        return False

    def unary() -> bool:
        t = tokens[pos[0]]
        pos[0] += 1
        if t == "-":
            return not unary()
        if t == "(":
            v = conj()
            pos[0] += 1                      # ')'
            return v
        return atom(t)

    def disj() -> bool:
        v = unary()
        while pos[0] < len(tokens) and tokens[pos[0]] == "OR":
            pos[0] += 1
            v = unary() or v
        return v

    def conj() -> bool:
        v = True
        while pos[0] < len(tokens) and tokens[pos[0]] != ")":
            v = disj() and v
        return v

    return conj()


def test_gmail_search_evaluator():
    SIM["now"] = START
    meta = {"from": "noreply@x.test", "to": "us@a.test", "cc": "", "subject": "thank you for your enquiry",
            "date": START}
    assert _match(_tokens("from:@x.test OR to:@x.test"), meta, "us@a.test")
    assert not _match(_tokens("from:@x.test -from:noreply -subject:(thank OR received)"), meta, "us@a.test")
    assert not _match(_tokens("from:me (to:@x.test OR cc:@x.test)"), meta, "us@a.test")
    meta2 = {**meta, "from": "us@a.test", "to": "jo@x.test", "subject": "hello"}
    assert _match(_tokens("from:me (to:@x.test OR cc:@x.test) newer_than:14d"), meta2, "us@a.test")


class FakeIMAP:
    def __init__(self, host, port, ssl_context=None):
        self.acct, self.folder = None, None

    def login(self, user, password):
        self.acct = user.lower()
        Mail.accounts.setdefault(self.acct, {}).setdefault("INBOX", [])

    def list(self):
        return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
                      b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"']

    def status(self, mbox, what):
        box = Mail.accounts[self.acct].get("INBOX", [])
        return "OK", [f'"INBOX" (UIDNEXT {max([u for u, _r, _m in box] or [0]) + 1} UIDVALIDITY 7)'.encode()]

    def select(self, mbox, readonly=False):
        assert readonly, "mailboxes must be opened read-only"
        self.folder = mbox.strip('"')
        return "OK", [b"1"]

    def response(self, code):
        return code, [b"7"]

    def _box(self):
        acct = Mail.accounts[self.acct]
        if self.folder == ALL_MAIL:
            return [x for f in ("INBOX", "[Gmail]/Sent Mail") for x in acct.get(f, [])]
        return acct.get(self.folder, [])

    def search(self, charset, *args):           # Gmail X-GM-RAW (send_gate's read-only checks)
        assert args[0] == "X-GM-RAW"
        q = args[1].strip('"')
        hits = [str(i) for i, (_u, _r, m) in enumerate(self._box(), 1) if m and _match(_tokens(q), m, self.acct)]
        return "OK", [" ".join(hits).encode()]

    def uid(self, cmd, *args):
        box = self._box()
        if cmd == "SEARCH":
            key, vals = args[1], [v.strip('"').lower() for v in args[2:]]
            if key == "UID":
                lo = int(vals[0].split(":")[0])
                hits = [u for u, _r, _m in box if u >= lo]
            elif key == "SINCE":
                hits = [u for u, _r, _m in box]
            else:
                hits = [u for u, raw, _m in box if vals[-1] in raw.decode("utf-8", "ignore").lower()]
            return "OK", [" ".join(map(str, hits)).encode()]
        if cmd == "FETCH":
            assert "PEEK" in args[1], "never mark messages read"
            by_uid = {u: r for u, r, _m in box}
            out = []
            for uid in (int(x) for x in str(args[0]).split(",")):
                raw = by_uid[uid]
                if "HEADER" in args[1]:
                    raw = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                out += [(f"{uid} (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
            return "OK", out
        raise AssertionError(cmd)

    def append(self, mbox, flags, date_time, message):
        Mail.accounts[self.acct].setdefault(mbox.strip('"'), []).append((0, message, {}))
        return "OK", [b""]

    def store(self, *a):
        raise AssertionError("never change flags")

    def expunge(self):
        raise AssertionError("never delete")

    def close(self):
        pass

    def logout(self):
        pass


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=None, context=None):
        pass

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append((W.day, msg))
        raw = msg.as_bytes(policy=policy.SMTP)
        if parseaddr(str(msg["From"]))[1].lower() == CFG["sales"]:
            Mail.add(CFG["sales"], raw, "[Gmail]/Sent Mail")
        if parseaddr(str(msg["To"]))[1].lower() == CFG["seed"]:
            Mail.add(CFG["seed"], raw, "INBOX")        # our domain is healthy: tests land in Inbox

    def quit(self):
        pass


def incoming(frm: str, subject: str, body: str, headers: dict | None = None) -> None:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, CFG["sales"], subject
    m["Date"] = formatdate(SIM["now"].timestamp(), localtime=True)
    m["Message-ID"] = make_msgid(domain=frm.split("@")[-1].strip(">"))
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body)
    Mail.add(CFG["sales"], m.as_bytes(policy=policy.SMTP), "INBOX")


def ray_sent(to: str, when: datetime) -> None:
    """Ray's own email from sales@ (in Gmail's Sent folder)."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = CFG["sales"], to, "ConstFix Ltd - repairs and maintenance"
    m["Date"] = formatdate(when.timestamp(), localtime=True)
    m["Message-ID"] = make_msgid(domain="constfix.test")
    m.set_content("Hello, I'm Ray from ConstFix Ltd.")
    Mail.add(CFG["sales"], m.as_bytes(policy=policy.SMTP), "[Gmail]/Sent Mail")


# ------------------------------------------------------------------ fixtures
@pytest.fixture(scope="module")
def shared_browser():
    """One Chromium for the whole module (the checker's inspections and every forms run share it)."""
    from playwright.sync_api import sync_playwright
    kw = {"headless": True, "args": ["--no-proxy-server", "--disable-background-networking", "--disable-component-update",
                                     "--disable-sync", "--disable-default-apps", "--no-first-run"]}
    if os.environ.get("CHROME_PATH"):
        kw["executable_path"] = os.environ["CHROME_PATH"]
    with sync_playwright() as pw:
        br = pw.chromium.launch(**kw)
        yield br
        br.close()


@pytest.fixture
def sim(ctx, shared_browser, monkeypatch, tmp_path):
    W.__init__()
    REG.clear()
    REG.update(ALL)
    Mail.accounts = {}
    FakeSMTP.sent = []
    gate._conns.clear()
    SIM["now"] = START
    CFG["sales"] = str(ctx.limits.get("identity", "reply_to")).lower()
    ctx.now = lambda: SIM["now"]
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(fetch_handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.allow_privacy_tickbox = True            # Ray (15 Dec): yes to privacy-consent boxes, never marketing
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    from leadbot.finder import guess
    monkeypatch.setattr(guess, "resolves", lambda host: host.removeprefix("www.") in REG)     # fake DNS
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(gate, "_imap_factory", FakeIMAP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    s = CFG["sales"]
    ctx.settings.sales_mailbox = Mailbox(s, "smtp.test", 587, "imap.test", 993, s, "pw", "sales")
    ctx.settings.outreach_mailboxes = []
    ctx.settings.seed_inboxes = [Mailbox(CFG["seed"], "smtp.test", 587, "imap.test", 993, CFG["seed"], "pw", "seed")]
    import leadbot.forms
    from leadbot.forms import browser as B
    from leadbot.forms import submit as S
    real_new_page, real_inspect = B.new_page, leadbot.forms.inspect_form

    def new_page(browser, timeout_ms: int = 15_000):
        page = real_new_page(browser, timeout_ms)
        page.context.route("**/*", _router)
        return page

    monkeypatch.setattr(B, "new_page", new_page)
    monkeypatch.setattr(leadbot.forms, "inspect_form",
                        lambda c, fid, browser=None: real_inspect(c, fid, browser=browser or shared_browser))
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 20)        # wait 5 s (not 20) for a result that never comes
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)       # local fake sites answer within 1 s (live: 8 s each)
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)
    ctx.browser = shared_browser
    return ctx


# ------------------------------------------------------------------ the fortnight
def at(day: int, h: int, mi: int = 0) -> datetime:
    return (START + timedelta(days=day - 1)).replace(hour=h, minute=mi)


@pytest.mark.slow                        # B6: 15 s+ of real time; still in every full run
def test_fortnight_end_to_end(sim, monkeypatch):
    ctx, db = sim, sim.db
    from leadbot import hygiene, portals, ray_sync, warm
    from leadbot.facts import OPT_OUT_LINE, SAFE_OPT_OUT
    from leadbot.finder import ch_bulk, osm
    from leadbot.finder.store import Store
    from leadbot.forms import submit as S
    from leadbot.forms.submit import done_today, submit_due_forms
    from leadbot.outreach_mail import daily_caps, poll_replies, run_placement_tests, send_due
    from leadbot.telegram_bot import TelegramBot

    db.suppress("domain", CLIENT, "client (exclude list)", "seed")            # an existing client: never contacted
    real_submit = S._submit

    def crashing_submit(page, form, *a, **kw):                               # the bot dies right after the click
        res = real_submit(page, form, *a, **kw)
        if "hotel-crash" in page.url:
            raise RuntimeError("simulated crash after the click")
        return res

    monkeypatch.setattr(S, "_submit", crashing_submit)
    table, emails_by_day = [], defaultdict(int)

    def forms_run(day: int, h: int = 9) -> dict:
        SIM["now"] = at(day, h)
        return submit_due_forms(ctx, 40, sleep=lambda s: None, browser=ctx.browser)

    def poll(day: int, h: int):
        SIM["now"] = at(day, h)
        return poll_replies(ctx)

    def hosts_on(day: int) -> list[str]:
        return sorted(h for d, h, _x in W.posts if d == day)

    def row(day, note):
        table.append((day, at(day, 9).strftime("%a %d %b"), len(hosts_on(day)), emails_by_day[day], note))

    # ---- day 1 (Mon 30 Nov): DRY RUN. find (OpenStreetMap + Companies House bulk file), check, fill only
    W.day = 1
    assert ctx.dry_run
    for dom in RAY_EMAILED:                                                 # Ray's own emails, 5 days ago
        ray_sent("Jane Doe <jane" + "@" + dom + ">", START - timedelta(days=5, hours=-7))
    SIM["now"] = at(1, 7, 10)
    rs = ray_sync.run(ctx)
    assert rs.get("rows") == 2 and not rs.get("error"), rs
    assert {r["domain"] for r in db.all("SELECT domain FROM contact_history WHERE source='ray_sent'")} == \
        set(RAY_EMAILED)
    SIM["now"] = at(1, 7, 15)
    smtp_before = len(FakeSMTP.sent)
    pt = portals.run_monthly(ctx)                                           # supplier portals: tasks for Ray only
    assert pt["queued"] >= 1 and db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='portal'") == pt["queued"], pt
    assert len(FakeSMTP.sent) == smtp_before and not W.posts               # nothing sent by it
    poll(1, 7)                                                              # first poll only remembers where it is
    SIM["now"] = at(1, 7, 30)
    ids = osm.discover(ctx, Store(ctx), 50)
    assert len(ids) >= len(FIRMS) - 1 - len(RAY_EMAILED), ids               # (the client may be refused at once)
    found = {r["domain"] for r in db.all("SELECT domain FROM firms")}
    assert not found & set(RAY_EMAILED), found & set(RAY_EMAILED)      # Ray emailed them: not even a new lead
    bulk = ch_bulk.discover(ctx, Store(ctx), 10)
    kept = {r["company_no"] for r in db.all("SELECT company_no FROM ch_bulk")}
    assert kept == {"07100018"}, kept                     # restaurant, Leeds and dissolved rows were dropped
    assert len(bulk) == 1 and db.scalar("SELECT domain FROM firms WHERE id=?", (bulk[0],)) == BULK_SITE
    for fid in [r["id"] for r in db.all("SELECT id FROM firms WHERE status='found'")]:
        check_firm(ctx, fid)
    st = {r["domain"]: (r["status"], r["channel"], r["reject_reason"]) for r in db.all("SELECT * FROM firms")}
    form_firms = [d for d, v in ALL.items() if v[3] in ("plain", "latecaptcha", "consent", "shortbox", "unconfirmed",
                                                         "branch")
                  and d not in LATER and d != CLIENT and d not in RAY_EMAILED]
    for dom in form_firms:
        assert st[dom][:2] == ("verified", "form"), (dom, st[dom])
    assert st["india-blocks.test"][:2] == ("verified", "email"), st["india-blocks.test"]
    assert st["charlie-estates.test"][0] == "rejected" and "captcha" in (st["charlie-estates.test"][2] or "").lower()
    assert CLIENT not in st or st[CLIENT][0] in ("rejected", "dnc"), st.get(CLIENT)
    W.captcha_live = True                                                   # lima's site now loads a CAPTCHA
    c = forms_run(1)
    assert c["dry_run"] >= 10 and c["sent"] == 0 and c["skipped_captcha"] == 1, c
    assert not W.posts, "dry run must never submit"
    row(1, f"DRY RUN: {len(ids) + len(bulk)} found (OSM + CH bulk file), "
           f"{sum(1 for v in st.values() if v[0] == 'verified')} verified, {c['dry_run']} filled, 0 submitted")

    # ---- night 1 -> 2: data hygiene finds the branch site of the same company
    SIM["now"] = at(2, 2, 30)
    hyg = hygiene.run_nightly(ctx)
    papa = {r["domain"]: r["status"] for r in db.all("SELECT domain, status FROM firms WHERE domain LIKE 'papa-%' OR domain LIKE 'papa.%'")}
    assert sorted(papa.values()) == ["dup", "verified"], (papa, hyg)
    xr = db.one("SELECT status, reject_reason FROM firms WHERE domain='xray-blocks.test'")
    assert xr["status"] == "excluded" and "mayfords" in xr["reject_reason"].lower(), (dict(xr), hyg)   # client-owned
    assert db.is_suppressed("domain", "xray-blocks.test")

    # ---- day 2 (Tue 1 Dec): LIVE
    W.day = 2
    ctx.settings.dry_run = False
    SIM["now"] = at(2, 7, 40)
    run_placement_tests(ctx)                                                 # spam-check round
    SIM["now"] = at(2, 8, 0)
    pl = run_placement_tests(ctx)
    assert pl["inbox"] >= 1, pl
    c = forms_run(2)
    kept_papa = next(d for d, v in papa.items() if v == "verified")
    skip2 = {"lima-blocks.test", "xray-blocks.test", *RAY_EMAILED}       # CAPTCHA now, client-owned, Ray emailed
    expect = sorted({d for d in form_firms if not d.startswith("papa-") and d not in skip2} | {kept_papa})
    if hosts_on(2) != expect:
        miss = set(expect) - set(hosts_on(2))
        info = [(dict(f), [dict(e) for e in db.all("SELECT type, data FROM events WHERE firm_id=? ORDER BY id DESC "
                                                   "LIMIT 4", (f["id"],))])
                for f in db.all("SELECT id, domain, status, channel, form_url, form_notes, fact_quote FROM firms")
                if f["domain"] in miss]
        raise AssertionError((sorted(miss), set(hosts_on(2)) - set(expect), c, info))
    posted = {h: x for d, h, x in W.posts if d == 2}
    for data in posted.values():                                             # identity on every form
        assert data["your-email"].lower() == CFG["sales"]
        assert "8144" not in json.dumps(data) and "info@" not in json.dumps(data)
    nov = posted["november-blocks.test"]
    assert nov.get("privacy") == "on" and "news" not in nov                  # consent ticked, marketing never
    osc = posted["oscar-blocks.test"]["message"]
    assert len(osc) <= SHORTBOX and (OPT_OUT_LINE in osc.replace("\r\n", "\n") or SAFE_OPT_OUT in osc.replace("\r\n", "\n")), osc    # posted with CRLF
    assert len(posted["alpha-blocks.test"]["message"]) > len(osc)            # the others got the full message
    q = db.one("SELECT m.status, m.blocked_reason FROM messages m JOIN firms f ON f.id=m.firm_id "
               "WHERE f.domain='quebec-blocks.test' AND m.channel='form' AND m.sent_at IS NOT NULL")
    assert q["status"] == "sent" and (q["blocked_reason"] or "").startswith("sent_unconfirmed"), dict(q)
    h = db.one("SELECT m.status, m.blocked_reason FROM messages m JOIN firms f ON f.id=m.firm_id "
               "WHERE f.domain='hotel-crash.test' AND m.channel='form' AND m.sent_at IS NOT NULL")
    assert h["status"] == "sent" and "result unknown" in (h["blocked_reason"] or ""), dict(h)
    variants = {r["variant"] for r in db.all("SELECT variant FROM messages WHERE channel='form' AND kind='first' "
                                             "AND status='sent'")}
    assert len(variants) >= 2, variants                                      # the first-message wording varies
    SIM["now"] = at(2, 11, 0)
    caps = daily_caps(ctx)
    e = send_due(ctx)
    emails_by_day[2] += e.get("sent", 0)
    assert e.get("sent", 0) == 1 and e.get("sent", 0) <= sum(caps.values()), (e, caps)
    SIM["now"] = at(2, 9, 30)                                                # automatic acknowledgements
    incoming("Alpha Block Management <noreply@alpha-blocks.test>", "Thank you for your enquiry",
             "Thank you for contacting Alpha Block Management. We have received your enquiry and will be in touch.",
             {"Auto-Submitted": "auto-replied"})
    incoming("Foxtrot <no-reply@foxtrot-blocks.test>", "We have received your message",
             "This is an automatic confirmation. Ticket #48213. Please do not reply to this email.",
             {"Auto-Submitted": "auto-generated", "Precedence": "auto_reply"})
    crm = "Romeo Block Management via Reapit <notifications" + "@" + "reapit.com>"   # a CRM sends it, not Romeo
    incoming(crm, "Enquiry received - Romeo Block Management",
             "Thank you for your enquiry. A member of the Romeo Block Management team will be in touch shortly.\n\n"
             "Your enquiry:\n" + posted["romeo-blocks.test"]["message"][:200])
    poll(2, 12)
    row(2, f"LIVE: spam check inbox; {c['sent'] + c['sent_unconfirmed']} sent ({c['sent_unconfirmed']} unconfirmed: crash + no confirmation); 1 email; "
           f"3 auto-acks ignored (1 via a CRM)")

    # ---- day 3 (Wed 2 Dec): a real reply, an approval, Ray's /stop; the 250 cap with 2 new firms
    W.day = 3
    SIM["now"] = at(3, 8, 30)
    incoming("Jo Patel <jo@bravo-lettings.test>", "Re: Repairs and maintenance contractor",
             "Hi Ray,\n\nThanks for getting in touch. Could you send over your public liability insurance "
             "certificate and RAMS?\n\nJo")
    incoming("Mark Hill <mark@delta-property.test>", "Re: Contractor",
             "Hi Ray, thanks - we've added you to our approved contractor list. Welcome on board.\n\nMark")
    poll(3, 9)
    stat = {r["domain"]: r["status"] for r in db.all("SELECT domain, status FROM firms")}
    assert stat["bravo-lettings.test"] == "replied", stat
    assert stat["delta-property.test"] == "approved", stat
    for d in ("alpha-blocks.test", "foxtrot-blocks.test", "romeo-blocks.test"):
        assert stat[d] == "contacted", (d, stat[d])                          # auto-acks are not replies
    cats = {r["category"] for r in db.all("SELECT category FROM replies")}
    assert "autoack" in cats and {"certs", "approved"} & cats, cats
    docs = [t for t, *_ in ctx.notifier.sent if "Documents for Bravo" in str(t)]
    assert docs and "Insurance certificate" in docs[0] and "Only you: RAMS" in docs[0], docs   # warm lead checklist
    bot = TelegramBot(ctx, ctx.notifier)
    bot.handle_command("/stop echo-management.test")
    assert db.scalar("SELECT status FROM firms WHERE domain='echo-management.test'") == "dnc"
    bot.handle_command("/approved whiskey-blocks.test")
    assert db.scalar("SELECT status FROM firms WHERE domain='whiskey-blocks.test'") == "approved"
    smtp_before = len(FakeSMTP.sent)
    SIM["now"] = at(3, 10)
    warm.run(ctx)                                                           # nudges Ray; never sends on its own
    assert len(FakeSMTP.sent) == smtp_before
    store = Store(ctx)
    for dom, (name, _num, pc, _k) in LATER.items():
        fid = store.add(name=name, website=f"http://{dom}", source="test_source", segment="core", postcode=pc)
        assert fid and check_firm(ctx, fid) == "verified", dom
    dummy = db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                      "('Cap Filler Ltd','cap-filler.test','http://cap-filler.test/','test','dnc')")
    from leadbot.forms.caps import forms_cap_today
    cap = forms_cap_today(ctx)                                               # 500 since Ray's 15 Dec message
    for _ in range(cap - 1):                                                 # all but one already sent today
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (dummy, "form", "first", "x", "sent", "2026-12-02 08:00:00"))
    c = forms_run(3)
    day3 = hosts_on(3)
    assert len(day3) == 1 and day3[0] in LATER, (day3, c)
    assert done_today(ctx) == cap
    db.execute("DELETE FROM messages WHERE firm_id=?", (dummy,))           # test scaffolding only
    row(3, f"reply asking for docs (checklist to Ray) + approval + /approved + /stop; {cap} cap: {cap - 1} sent -> 1 form")

    # ---- days 4..15: daily runs; only the other new firm (day 4) is due
    for day in range(4, 16):
        W.day = day
        c = forms_run(day)
        SIM["now"] = at(day, 11)
        e = send_due(ctx)
        emails_by_day[day] += e.get("sent", 0)
        if day == 4:
            assert hosts_on(4) == [h for h in LATER if h not in day3], (hosts_on(4), c)
        else:
            assert not hosts_on(day), (day, hosts_on(day), c)
        row(day, c.get("note") or ("new firm" if hosts_on(day) else "nothing due (rotation is 14 days)"))

    # ---- day 16 (Tue 15 Dec): rotation, 14 days after day 2
    W.day = 16
    SIM["now"] = at(16, 7, 40)
    run_placement_tests(ctx)
    c = forms_run(16)
    rot = hosts_on(16)
    row(16, f"2-week rotation: {len(rot)} firms")

    print("\nday  date        forms  emails  note")
    for day, date_s, n, em, note in table:
        print(f"{day:>3}  {date_s:10}  {n:>5}  {em:>6}  {note}")
    print("rotation day 16 ->", ", ".join(h.split("-")[0].split(".")[0] for h in rot))

    # ---- invariants
    by_host = defaultdict(list)
    for d, hst, data in W.posts:
        by_host[hst].append((d, data))
    never = {CLIENT, "charlie-estates.test", "lima-blocks.test", "india-blocks.test", "xray-blocks.test",
             *RAY_EMAILED} | {d for d, v in papa.items() if v == "dup"}
    assert not never & set(by_host), never & set(by_host)                    # client, CAPTCHA, email-only, dup branch
    for hst, sends in by_host.items():
        days = [d for d, _x in sends]
        assert all(b - a >= 14 for a, b in zip(days, days[1:])), (hst, days)  # never twice inside 14 days
    assert [d for d, _x in by_host["hotel-crash.test"]].count(2) == 1         # no double submit after the crash
    expect_rot = sorted(set(hosts_on(2)) - {"bravo-lettings.test", "delta-property.test", "echo-management.test",
                                            "whiskey-blocks.test"})
    assert rot == expect_rot, (rot, expect_rot)       # auto-acks (also via a CRM), unconfirmed and crash all rotate
    honest = ("a couple of weeks ago", "a few weeks ago", "wrote before", "short note again", "got in touch",
              "earlier", "again")
    for hst in rot:                                   # rotation wording admits the earlier contact, and changes
        if hst == "oscar-blocks.test":                # small box: see test_small_box_rotation_keeps_its_admission
            continue
        msg = [x for d, x in by_host[hst] if d == 16][0]["message"]
        first = [x for d, x in by_host[hst] if d == 2][0]["message"]
        assert any(w in msg for w in honest) and "only follow-up" not in msg, msg
        assert msg != first, hst
    assert all(n <= 50 for n in emails_by_day.values())
    emailed = {parseaddr(str(m["To"]))[1].split("@")[-1] for _d, m in FakeSMTP.sent}
    assert "victor-blocks.test" not in emailed and "india-blocks.test" in emailed       # Ray's emails count


def test_unconfirmed_form_rejoins_rotation(sim):
    """A form submitted but with no confirmation (or a crash after the click) counts as a contact in send_gate's
    touches(), so it rotates 14 days later like any other form (fixed on master by agent 2)."""
    ctx, db = sim, sim.db
    from leadbot.checker.gate import touches
    from leadbot.forms.submit import rotation_due
    fid = db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate, "
                    "form_notes) VALUES ('Hotel Block Management Ltd','hotel-crash.test','http://hotel-crash.test/',"
                    "'test','contacted','form','http://hotel-crash.test/contact-us',1,'{\"usable\": true}')")
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, blocked_reason) VALUES "
              "(?,?,?,?,?,?,?)", (fid, "form", "first", "x", "failed", "2026-12-01 09:00:00", "result unknown"))
    SIM["now"] = at(16, 9)
    past, _ = touches(ctx, db.one("SELECT * FROM firms WHERE id=?", (fid,)))
    assert past and past[-1][1] == "form"                                   # the gate counts it as a contact
    assert fid in [r["id"] for r in rotation_due(ctx, 10)], "an unconfirmed form never rotates"


def test_one_bad_day_does_not_lose_a_form_lead(sim):
    """Site down (503) on the first live day: the form must still go on a later day (retry once), not be dropped."""
    ctx, db = sim, sim.db
    from leadbot.finder.store import Store
    from leadbot.forms.submit import submit_due_forms
    REG["sierra-blocks.test"] = ("Sierra Block Management Ltd", "07100019", "E6 1AA", "flaky")
    fid = Store(ctx).add(name="Sierra Block Management Ltd", website="http://sierra-blocks.test", source="test",
                         segment="core")
    assert check_firm(ctx, fid) == "verified"
    assert db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"
    ctx.settings.dry_run = False
    W.flaky_days = {2}
    for day in (2, 3):
        W.day = day
        SIM["now"] = at(day, 9)
        submit_due_forms(ctx, 5, sleep=lambda s: None, browser=ctx.browser)
    assert [d for d, h, _x in W.posts if h == "sierra-blocks.test"] == [3], \
        dict(db.one("SELECT channel, form_notes FROM firms WHERE id=?", (fid,)))


def test_small_box_rotation_keeps_its_admission():
    """A rotation message squeezed into a 380-character box should still say we wrote before."""
    from leadbot.facts import OPT_OUT_LINE, SIGN_OFF
    from leadbot.forms.submit import fit_message
    body = ("Hello,\n\nI saw that Oscar Block Management was founded in 1998 and now manages 140 blocks across "
            "Hackney, Islington and Haringey. I'm Ray from ConstFix Ltd, a London repairs and maintenance "
            "contractor. We wrote before, so apologies if this has already reached you.\n\nWe already work for "
            "Urang, Crabtree, IPM and Rendall & Rittner. Could we be added to your approved contractor list?\n\n"
            f"{OPT_OUT_LINE}\n\n{SIGN_OFF}\nRay, ConstFix Ltd")
    out = fit_message(body, 380)
    assert out and OPT_OUT_LINE in out
    assert "wrote before" in out, out


def test_ray_emailed_firm_gets_a_first_form_after_30_days(sim):
    """Coordinator rule (15 Dec): Ray's own email blocks the bot for 30 days only; after that a first form is fine.
    The firm was already a lead in the database when Ray emailed it."""
    ctx, db = sim, sim.db
    from leadbot import ray_sync
    from leadbot.forms.submit import submit_due_forms
    REG["uniform-blocks.test"] = ("Uniform Block Management Ltd", "07100024", "N9 1AA", "plain")
    REG["yankee-blocks.test"] = ("Yankee Block Management Ltd", "07100025", "N10 1AA", "plain")
    ids = {d: db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                        (REG[d][0], d, f"http://{d}/", "test", "found")) for d in ("uniform-blocks.test",
                                                                                     "yankee-blocks.test")}
    for d in ids:
        assert check_firm(ctx, ids[d]) == "verified", d
    ray_sent("Jane Doe <jane" + "@uniform-blocks.test>", at(2, 9) - timedelta(days=31))   # over 30 days ago
    ray_sent("Jane Doe <jane" + "@yankee-blocks.test>", at(2, 9) - timedelta(days=20))    # inside the 30 days
    SIM["now"] = at(2, 7)
    assert ray_sync.run(ctx)["rows"] == 2
    ctx.settings.dry_run = False
    W.day = 2
    SIM["now"] = at(2, 9)
    c = submit_due_forms(ctx, 5, sleep=lambda s: None, browser=ctx.browser)
    why = [dict(r) for r in db.all("SELECT firm_id, type, data FROM events WHERE type IN ('send_gate','form_skipped') "
                                   "AND firm_id IN (?,?) ORDER BY id", tuple(ids.values()))]
    assert sorted({h for _d, h, _x in W.posts}) == ["uniform-blocks.test"], (c, why)


def test_finder_takes_a_firm_ray_emailed_over_30_days_ago(sim):
    ctx, db = sim, sim.db
    from leadbot import ray_sync
    from leadbot.finder.store import Store
    REG["uniform-blocks.test"] = ("Uniform Block Management Ltd", "07100024", "N9 1AA", "plain")
    ray_sent("Jane Doe <jane" + "@uniform-blocks.test>", at(2, 9) - timedelta(days=31))
    SIM["now"] = at(2, 7)
    assert ray_sync.run(ctx)["rows"] == 1
    assert Store(ctx).add(name="Uniform Block Management Ltd", website="http://uniform-blocks.test",
                          source="test", segment="core")
