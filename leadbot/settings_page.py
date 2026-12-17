"""Settings page for Ray: paste keys and passwords here (only Ray sees them; values are never shown back).

Runs inside the server, bound to localhost only. Ray reaches it through an encrypted SSH tunnel from his PC
(http://localhost:8765). Saves to <data>/secrets.env (chmod 600). The bot notices the change and restarts.
"""
from __future__ import annotations

import html
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

DATA = Path(os.environ.get("LEADBOT_DATA_DIR", "/data"))
SECRETS = DATA / "secrets.env"

FIELDS = [
    # (key, label, help, kind)
    ("TELEGRAM_TOKEN", "Telegram bot token", "From BotFather's message for @ConstFixLeadsBot (the long code after 'Use this token').", "secret"),
    ("LLM_PROVIDER", "AI provider", "Which AI writes the emails.", "choice:anthropic|openai"),
    ("LLM_KEY", "AI key", "Anthropic: console.anthropic.com > API keys. OpenAI: platform.openai.com > API keys.", "secret"),
    ("COMPANIES_HOUSE_KEY", "Companies House key", "Free. developer.company-information.service.gov.uk > Your applications > REST key.", "secret"),
    ("BRAVE_KEY", "Brave Search key", "api-dashboard.search.brave.com > API keys.", "secret"),
    ("GOOGLE_PLACES_KEY", "Google Places key", "Google Cloud > APIs & Services > Credentials.", "secret"),
    ("MILLIONVERIFIER_KEY", "MillionVerifier key", "app.millionverifier.com > API.", "secret"),
    ("HUNTER_KEY", "Hunter key (later)", "Only when the Hunter trial starts.", "secret"),
    ("REED_API_KEY", "Reed jobs key (Fixflo job-ad leads)", "Free. reed.co.uk/developers/jobseeker > register; the key arrives by email. Empty = off.", "secret"),
    ("ADZUNA_APP_ID", "Adzuna app ID (Fixflo job-ad leads)", "Free. developer.adzuna.com > sign up > Dashboard. Empty = off.", "text"),
    ("ADZUNA_APP_KEY", "Adzuna app key", "Same Adzuna dashboard as the app ID.", "secret"),
    ("SALES_ADDRESS", "sales@ address", "Ray's sales mailbox (already filled in).", "text"),
    ("SALES_PASSWORD", "sales@ app password", "The 16-letter app password from myaccount.google.com/apppasswords (signed in as sales@).", "secret"),
    ("SEED_1_ADDRESS", "Spam-check Gmail address", "A Gmail we own, used only to see if our emails land in Inbox or Spam.", "text"),
    ("SEED_1_PASSWORD", "Spam-check Gmail app password", "App password for that Gmail.", "secret"),
    ("SEED_2_ADDRESS", "Spam-check inbox 2 (optional)", "e.g. a Yahoo address.", "text"),
    ("SEED_2_PASSWORD", "Spam-check inbox 2 app password", "", "secret"),
    ("SEED_2_IMAP_HOST", "Spam-check inbox 2 IMAP server", "Yahoo: imap.mail.yahoo.com", "text"),
    ("OUTREACH_CSV", "Infraforge mailboxes", "Paste Infraforge's mailbox export (CSV) here: one line per mailbox with address, password, SMTP host/port, IMAP host/port.", "textarea"),
    # B4 16 Dec: AI calls (OFF until limits voice.enabled). Never typed anywhere else (chat, git, logs).
    ("SIP_SERVER", "AI calls: SIP server (your switchboard provider)", "From your provider's 'third-party phone / softphone' settings, e.g. sip.provider.co.uk. Telnyx trial: sip.telnyx.com. Empty = off.", "text"),
    ("SIP_USER", "AI calls: SIP username", "The desk-phone / softphone username your provider gives you. Telnyx: the credential connection's username.", "text"),
    ("SIP_PASSWORD", "AI calls: SIP password", "The desk-phone / softphone password. Telnyx: the credential connection's password.", "secret"),
    ("SIP_CALLER_ID", "AI calls: number to show", "One of YOUR numbers, with country code (+44..., or the Telnyx trial number +1...). Never 020 8144 8113.", "text"),
    ("SIP_TRANSPORT", "AI calls: SIP transport", "udp unless your provider says tcp (Telnyx takes either).", "choice:|udp|tcp"),
    ("SIP_REGISTER", "AI calls: register the line?", "yes = the bot's phone box signs in like a desk phone (incoming calls to it are refused as busy, never answered). no = outbound calls only (works with a Telnyx credential connection; best on a line other phones share).", "choice:|yes|no"),
    # LOOPBACK 17 Dec: off unless Ray says yes (OPEN DECISION): the robot tester's Telnyx round trip
    ("SIP_ROBOT_INBOUND", "AI calls: robot test calls ring back in?", "yes = Sarah's robot test calls may go out through your line to your OWN number and come back in to the robot tester (real network test, a few pence; capped). Only a call from your own number, while a robot test call is expected, is answered; every other incoming call is still refused as busy. Needs the number's incoming calls routed to this line in the Telnyx portal. Empty / no = off.", "choice:|no|yes"),
    ("VOICE_TEST_NUMBER", "AI calls: your own phone for test calls", "With country code, e.g. +995 5xx xxx xxx or +44 7xxx xxxxxx. Only this number is called while calls are in test mode (Mini App: 'Call my test number'). On a Telnyx trial it must be the number you verified there.", "text"),
    # FOLLOWUP 17 Dec: where a test call's details email goes (never the address said on the call)
    ("VOICE_TEST_EMAIL", "AI calls: your own email for test calls", "The details email after a test call to your own phone goes here, never to an address said on the call. Empty = test calls are never emailed. Never info@.", "text"),
    ("CARTESIA_API_KEY", "AI calls voice: Cartesia API key (optional)", "A natural British voice instead of the built-in one. play.cartesia.ai > API keys. Empty = the built-in voice.", "secret"),
    ("ELEVENLABS_API_KEY", "AI calls voice: ElevenLabs API key (optional)", "elevenlabs.io > Profile > API keys. Used if no Cartesia key.", "secret"),
    ("DEEPGRAM_API_KEY", "AI calls hearing: Deepgram API key (optional)", "Only if ElevenLabs' speech-to-text isn't available: console.deepgram.com > API Keys > Create a New API Key (role Member). Sarah then hears callers with Deepgram instead of the built-in speech-to-text. Also her voice only if no Cartesia / ElevenLabs key.", "secret"),
    ("ASTERISK_ARI_PASSWORD", "AI calls: internal phone-box password", "Any long random text (only the bot and its phone box use it).", "secret"),
    ("TWILIO_ACCOUNT_SID", "AI calls fallback: Twilio account SID", "Only if the switchboard route is not possible. console.twilio.com.", "text"),
    ("TWILIO_AUTH_TOKEN", "AI calls fallback: Twilio auth token", "console.twilio.com > Account info.", "secret"),
    ("TWILIO_FROM", "AI calls fallback: Twilio number to call from", "A number you own (or verified as caller ID).", "text"),
    ("ALLOW_PRIVACY_TICKBOX", "Tick 'I agree to your privacy policy' boxes on forms?", "Your one-time decision.", "choice:|yes|no"),
]

STYLE = """body{font-family:system-ui,Segoe UI,Arial;max-width:760px;margin:24px auto;padding:0 16px;color:#262626;background:#F6F5F3}
h1{font-size:22px}label{font-weight:600;display:block;margin-top:18px}small{color:#666;display:block;margin:2px 0 6px}
input,select,textarea{width:100%;padding:9px;font-size:15px;border:1px solid #bbb;border-radius:6px;box-sizing:border-box}
textarea{height:110px;font-family:monospace;font-size:12px}.set{color:#0a7d32;font-weight:600}.box{background:#fff;padding:16px 20px;border-radius:10px}
button{margin-top:22px;background:#D90000;color:#fff;border:0;padding:12px 26px;font-size:16px;border-radius:8px;cursor:pointer}
.ok{background:#e8f5ec;padding:12px;border-radius:8px}"""


def read_secrets(path: Path | None = None) -> dict[str, str]:
    path = path or SECRETS
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v
    return out


def parse_outreach_csv(text: str) -> dict[str, str]:
    """Accepts lines 'address,password,smtp_host,smtp_port,imap_host,imap_port' (header line optional)."""
    env: dict[str, str] = {}
    n = 0
    for raw in text.splitlines():
        parts = [p.strip().strip('"') for p in raw.replace(";", ",").replace("\t", ",").split(",")]
        if len(parts) < 2 or "@" not in parts[0] or parts[0].lower().startswith(("email", "address")):
            continue
        n += 1
        if n > 20:
            break
        keys = ["ADDRESS", "PASSWORD", "SMTP_HOST", "SMTP_PORT", "IMAP_HOST", "IMAP_PORT"]
        for k, v in zip(keys, parts):
            if v:
                env[f"OUTREACH_{n}_{k}"] = v
    return env


def write_secrets(values: dict[str, str], path: Path | None = None) -> None:
    """Atomic: a temp file created 600 from the start (never readable by others, not even for a moment), then
    renamed over secrets.env. Used by this page and by the Mini App's AI-calls keys (app_api.voice_keys_save)."""
    path = path or SECRETS
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# ConstFix Leads secrets. Written by the settings page. Never share this file."]
    lines += [f"{k}={v}" for k, v in sorted(values.items()) if v != ""]
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def claim_code(cur: dict[str, str]) -> str:
    return cur.get("TELEGRAM_CLAIM_CODE") or secrets.token_hex(3)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # never log request bodies
        pass

    def _page(self, body: str, status: int = 200):
        data = f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>" \
               f"<title>ConstFix Leads settings</title><style>{STYLE}</style>{body}".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        cur = read_secrets()
        rows = []
        for key, label, help_, kind in FIELDS:
            is_set = bool(cur.get(key)) or (key == "OUTREACH_CSV" and any(k.startswith("OUTREACH_1_") for k in cur))
            badge = " <span class=set>✓ saved</span>" if is_set else ""
            name = html.escape(key)
            if kind == "secret":
                ctrl = f"<input type=password name={name} autocomplete=off placeholder='{'leave empty to keep the saved one' if is_set else ''}'>"
            elif kind == "text":
                val = cur.get(key, "") or (default_sales_address() if key == "SALES_ADDRESS" else "")
                ctrl = f"<input type=text name={name} value='{html.escape(val)}'>"
            elif kind == "textarea":
                ctrl = f"<textarea name={name} placeholder='leave empty to keep the saved mailboxes'></textarea>"
            else:
                opts = kind.split(":", 1)[1].split("|")
                ctrl = f"<select name={name}>" + "".join(
                    f"<option value='{o}' {'selected' if cur.get(key, '') == o else ''}>{o or 'ask me each time'}</option>"
                    for o in opts) + "</select>"
            rows.append(f"<label>{html.escape(label)}{badge}</label><small>{html.escape(help_)}</small>{ctrl}")
        code = claim_code(cur)
        live = cur.get("DRY_RUN", "1") == "0"
        self._page(
            "<h1>ConstFix Leads: settings</h1>"
            "<p>Paste each key or password into its box and press <b>Save</b>. Saved values are never shown again. "
            "Leave a box empty to keep what's saved.</p>"
            f"<div class=box><form method=post>{''.join(rows)}"
            f"<input type=hidden name=TELEGRAM_CLAIM_CODE value='{code}'>"
            "<button type=submit>Save</button></form></div>"
            f"<p>After saving the Telegram token, open <b>@ConstFixLeadsBot</b> in Telegram and send: <b>/start {code}</b></p>"
            f"<p>Mode: <b>{'LIVE' if live else 'DRY RUN (nothing is really sent)'}</b>. Going live is done in Telegram with /golive.</p>"
        )

    def do_POST(self):
        length = min(int(self.headers.get("Content-Length", 0)), 200_000)
        form = {k: v[0].strip() for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        cur = read_secrets()
        for key, _label, _help, kind in FIELDS:
            if key == "OUTREACH_CSV":
                if form.get(key):
                    for k in [k for k in cur if k.startswith("OUTREACH_")]:
                        cur.pop(k)
                    cur.update(parse_outreach_csv(form[key]))
                continue
            val = form.get(key, "")
            if kind == "secret" and val == "":
                continue                       # keep saved secret
            if kind.startswith("choice") or kind == "text" or val:
                cur[key] = val.replace("\n", "").replace("\r", "")
        if key_ok(form.get("TELEGRAM_CLAIM_CODE", "")):
            cur.setdefault("TELEGRAM_CLAIM_CODE", form["TELEGRAM_CLAIM_CODE"])
        if not cur.get("SALES_ADDRESS"):
            cur["SALES_ADDRESS"] = default_sales_address()
        write_secrets(cur)
        n_out = len({k.split("_")[1] for k in cur if k.startswith("OUTREACH_") and k.endswith("_ADDRESS")})
        self._page("<h1>Saved ✓</h1><div class=ok>The bot restarts by itself in about a minute with the new settings. "
                   f"Outreach mailboxes saved: {n_out}.</div><p><a href='/'>Back to settings</a></p>")


def default_sales_address() -> str:
    """The reply-to address from the locked limits file (identity.reply_to)."""
    try:
        import yaml
        lim = yaml.safe_load(Path(os.environ.get("LEADBOT_LIMITS", "/app/config/limits.yaml")).read_text())
        return lim["identity"]["reply_to"]
    except Exception:
        return ""


def key_ok(code: str) -> bool:
    return code.isalnum() and 4 <= len(code) <= 16


def main():
    port = int(os.environ.get("SETTINGS_PORT", "8765"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
