"""Nightly form failure report (IMP3, 16 Dec; Ray kept finding failures one screenshot at a time).

Groups the last N hours' failed / blocked contact-form messages by WHAT went wrong - the site's own words where it
said something, else our reason - into plain-English groups, split into:

  our side   - the bot got something wrong (a required box left empty, a wrong format, Send did nothing, a box it
               couldn't reach, a form over several pages not finished ...). These are the ones to fix.
  their side - the site itself failed or refused (its own email broken, a server error, a broken form address, a
               firewall, a hidden "confirm you're human" check). Routed to Ray's queues; not the bot's fault.
  unclear    - the site showed an error without saying what (or "something went wrong").

Rows that were never a form attempt (pacing, message checks, Ray's CAPTCHA lane, superseded) are left out.

Read-only from the command line (allowed in the server diagnostics):
    python -m leadbot.tools.failure_report --hours 24 --top 10
The bot's nightly job (main.job_failure_report, 06:45 UK) sends the same report to Ray on Telegram and is the only
place that remembers which groups were seen before (kv 'failrep_seen'), so groups seen for the first time are marked
NEW. Nothing here changes a message, a firm or a send.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

SEEN_KEY = "failrep_seen"           # {group key: first-seen date}, written only by the nightly job

# Not form attempts at all (stopped before the browser, Ray's own lane, housekeeping): left out of the report.
NOT_AN_ATTEMPT = re.compile(
    r"stopped while pacing|^assist:|^body:|^subject:|fact looks like|superseded|sample for ray|^not a forms day|"
    r"over the daily cap|daily cap reached|^paused|dry run|^no fact quote|^not confirmed corporate|"
    r"^firm status is|^suppressed|^do-not-contact|rotation is for contact forms", re.I)

# (key, label, side, rule). First match wins, so the most specific rules come first. The rule is matched against the
# whole reason in lower case (quotes kept), so the site's own words count.
GROUPS: list[tuple[str, str, str, re.Pattern]] = [(k, label, side, re.compile(rx, re.I)) for k, label, side, rx in [
    ("human_check", "Hidden 'confirm you're human' check after Send (goes to your CAPTCHA queue)", "their",
     r"confirm (?:that )?you'?re (?:a )?human|verify (?:that )?you are (?:a )?human|are you (?:a )?human|"
     r"captcha|recaptcha|turnstile|hcaptcha|human verification|spam check failed|spamming\W+(?:\w+\W+){0,3}?javascript"),
    ("their_mail", "Their own email is broken, so nobody's messages reach them", "their",
     r"mail_failed|own email is broken|website'?s email is broken|smtp|phpmailer|email sending is not configured|email configuration is "
     r"incomplete|could not authenticate|mail server|message could not be sent|please email us|email us directly|"
     r"call us directly|please email [\w.+-]+@|could not be sent\. please"),
    ("their_firewall", "Their firewall or form service refused it (403)", "their",
     r"http 403|403 forbidden|form service refused|access denied|forbidden"),
    ("their_address", "Their form sends to a broken address (404 / 409)", "their",
     r"http 40[49]|404 page not found|page not found|doesn'?t exist"),
    # CONV1 (live 16 Dec #780 alixproperty): their page's own request to its form service failed ('Failed to fetch')
    ("their_endpoint", "Their form's own request failed ('Failed to fetch' / network error on their side)", "their",
     r"failed to fetch|networkerror when attempting"),
    # CONV1: a thank-you on their page while nothing left the browser, even pressed again (never tried again)
    ("their_not_connected", "Their form shows a thank-you but sends nothing (not connected)", "their",
     r"showed a thank-you .{0,120}but no request left the browser|form isn'?t connected to anything"),
    # FORMRATE1 17 Dec (live mdlettings 798/1019, step4property 788/1006, moritaestates 988/1016: each tried twice):
    # their page went on / emptied / hid the form as if sent, yet no request was seen leaving - never tried again
    ("page_moved_no_request", "Their page acted as if sent (moved on / emptied the form) but no request was seen",
     "unclear", r"nothing was sent: their page (?:went to another page|emptied the form|hid the form), but no request "
                r"left the browser"),
    ("their_server", "Their website crashed on Send (server error 5xx)", "their",
     r"http 5\d\d|server error 5\d\d|internal server error|server error\b|submission failed because of a server "
     r"error|network error"),
    ("mailto", "Form only opens an email program or WhatsApp (nothing goes to their website)", "their",
     r"mailto|only opens an email program|opens? (?:your|the) (?:email|mail) (?:program|app)|only opens whatsapp"),
    ("stale_page", "Page had gone stale ('refresh the page and try again')", "our",
     r"refresh the page|page (?:has )?expired|session (?:has )?expired|nonce|invalid token|security token"),
    ("wrong_format", "An answer was in the wrong format (phone, postcode, date ...)", "our",
     r"valid (?:phone|number|telephone|mobile|postcode|post code|zip|date|url|website|email)|"
     r"invalid (?:phone|number|telephone|postcode|date|format|url|email)|wrong format|correct format"),
    ("choice_missing", "A dropdown / choice / tick-box question was left unanswered", "our",
     r"please select|select an? |select one|choose (?:an? |one)|please choose|please tick|tick (?:one|a box)|"
     r"select an item|selection is required|no option (?:was )?selected"),
    ("cant_answer", "A required question the bot couldn't answer", "our", r"can'?t fill honestly|can'?t answer"),
    ("validation_failed", "Their form rejected one of our answers (fields marked in red)", "our",
     r"review the fields|correct the (?:errors|fields)|fix the errors|highlighted fields|errors? (?:in|with) (?:the|your) "
     r"(?:form|submission)"),
    ("answers_wiped", "Their page kept emptying our answers before Send (never pressed)", "our",
     r"kept emptying our answers"),
    ("required_missing", "A required box was left empty", "our",
     r"this field is required|please fill (?:out|in)|required fields?|is required|not yet filled in|left empty|"
     r"please enter|please complete|cannot be empty|can'?t be empty|must not be empty|missing"),
    ("box_unreachable", "The bot couldn't reach a box (hidden, off-screen or slow)", "our",
     r"locator\.|timeouterror|outside of the viewport|not visible|did not change its state|element is not|"
     r"detached from|time limit hit"),
    ("multi_step", "Form over several pages not finished", "our", r"multi-?step|several pages|never reached a message"),
    ("box_too_small", "Their message box is too small for our message", "our", r"message box too small"),
    ("send_grey", "Send button stayed greyed out (their form didn't accept our entries)", "unclear",
     r"greyed out|went grey|stayed grey|button (?:is |stayed )?disabled"),
    ("send_did_nothing", "Send did nothing: no request, form unchanged", "our",
     r"no confirmation and the form is unchanged|form is unchanged|send did nothing|nothing happened"),
    ("site_said_try_again", "The site said 'something went wrong / try again'", "unclear",
     r"something went wrong|try again|could not submit|couldn'?t send|could not be submitted|"
     r"there was (?:a|an) (?:problem|error)|error!"),
    ("site_error_no_text", "The site showed an error without saying what", "unclear",
     r"^error or validation message$|error or validation message\s*$|error shown"),
]]
SIDE_LABEL = {"our": "Our side (the bot got it wrong)", "their": "Their side (the site failed or refused)",
              "unclear": "Unclear (the site gave no reason)"}
QUOTE = re.compile(r"['‘’\"“”]([^'‘’\"“”]{3,160})['‘’\"“”]")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NUM = re.compile(r"\d+")
HONEYPOT_EMPTY = re.compile(r";?\s*left empty:\s*(?:leave (?:this field |this )?(?:empty|blank)|do not (?:fill|complete)[^;]*|"
                            r"if you are human[^;]*)\s*$", re.I)


def first_line(reason: str | None) -> str:
    """Playwright errors carry a multi-line 'Call log'; only the first line says what happened."""
    return (reason or "").strip().split("\n", 1)[0].strip()


def site_words(reason: str | None) -> str:
    """The site's own words when the reason quotes them ('…'), cleaned for display: no addresses, short."""
    m = QUOTE.search(first_line(reason))
    if not m:
        return ""
    t = EMAIL.sub("<their email>", m.group(1)).strip()
    return re.sub(r"\s+", " ", t)[:90]


def _norm(text: str) -> str:
    t = EMAIL.sub("@", text.lower())
    t = NUM.sub("#", t)
    t = re.sub(r"[^a-z#@ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:60]


def classify(reason: str | None) -> tuple[str, str, str] | None:
    """(group key, label, side) for one failed/blocked form's reason; None when it wasn't a form attempt."""
    line = HONEYPOT_EMPTY.sub("", first_line(reason))    # a trap box we rightly left empty isn't a missing answer
    if not line or NOT_AN_ATTEMPT.search(line):
        return None
    for key, label, side, rx in GROUPS:
        if rx.search(line):
            return key, label, side
    words = site_words(line) or line
    return f"other:{_norm(words)}", f"Other: {words[:80]}", "unclear"


def _since(now: datetime, hours: int) -> str:
    return (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def build(db, hours: int = 24, now: datetime | None = None, seen: dict | None = None) -> dict:
    """Everything the report shows, from messages + firms only (read-only)."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    since = _since(now, hours)
    rows = db.all("SELECT m.id, m.status, m.blocked_reason, m.created_at, f.name, f.domain FROM messages m "
                  "LEFT JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.created_at >= ? "
                  "AND m.status IN ('sent', 'failed', 'blocked') ORDER BY m.id DESC", (since,))
    groups: "OrderedDict[str, dict]" = OrderedDict()
    sent = failed = 0
    for r in rows:
        if r["status"] == "sent":
            sent += 1
            continue
        c = classify(r["blocked_reason"])
        if c is None:
            continue
        failed += 1
        key, label, side = c
        g = groups.setdefault(key, {"key": key, "label": label, "side": side, "n": 0, "examples": [], "words": []})
        g["n"] += 1
        if len(g["examples"]) < 3 and r["domain"] and r["domain"] not in g["examples"]:
            g["examples"].append(r["domain"])
        w = site_words(r["blocked_reason"])
        if w and w not in g["words"] and len(g["words"]) < 2:
            g["words"].append(w)
    seen = seen or {}
    for g in groups.values():
        g["new"] = bool(seen) and g["key"] not in seen      # nothing remembered yet: nothing is called new
    ordered = sorted(groups.values(), key=lambda g: (-g["n"], g["key"]))
    sides = {s: sum(g["n"] for g in ordered if g["side"] == s) for s in ("our", "their", "unclear")}
    return {"hours": hours, "since": since, "tries": sent + failed, "sent": sent, "failed": failed,
            "sides": sides, "groups": ordered}


def render(rep: dict, top: int = 10) -> str:
    """Plain text for Telegram and the diagnostics log."""
    h = rep["hours"]
    if not rep["failed"]:
        return f"🧯 Form failures, last {h} h: none out of {rep['tries']} tries."
    pct = round(100 * rep["failed"] / rep["tries"]) if rep["tries"] else 0
    s = rep["sides"]
    lines = [f"🧯 Form failures, last {h} h: {rep['failed']} of {rep['tries']} tries ({pct}%) · "
             f"our side {s['our']} · their side {s['their']} · unclear {s['unclear']}"]
    shown = rep["groups"][:top]
    for side in ("our", "their", "unclear"):
        gs = [g for g in shown if g["side"] == side]
        if not gs:
            continue
        lines.append(SIDE_LABEL[side] + ":")
        for g in gs:
            ex = ", ".join(g["examples"])
            said = f' · they said: "{g["words"][0]}"' if g["words"] and not g["key"].startswith("other:") else ""
            lines.append(f" {'🆕 ' if g['new'] else ''}{g['n']} × {g['label']}" + (f" (e.g. {ex})" if ex else "") + said)
    rest = rep["groups"][top:]
    if rest:
        lines.append(f" … and {sum(g['n'] for g in rest)} more in {len(rest)} smaller groups")
    new = [g for g in rep["groups"] if g["new"]]
    if new:
        lines.append(f"🆕 = not seen before ({len(new)} new kind{'s' if len(new) != 1 else ''} of failure)")
    return "\n".join(lines)


def short_lines(rep: dict, top: int = 3) -> list[str]:
    """/forms: the biggest groups in one or two lines."""
    if not rep["failed"]:
        return []
    s = rep["sides"]
    out = [f"🧯 Failures last {rep['hours']} h: {rep['failed']} (our side {s['our']}, their side {s['their']}, "
           f"unclear {s['unclear']})"]
    out += [f"   {g['n']} × {g['label']}" for g in rep["groups"][:top]]
    return out


def load_seen(db) -> dict:
    try:
        v = json.loads(db.kv_get(SEEN_KEY) or "{}")
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}


def nightly(ctx, hours: int = 24, now: datetime | None = None) -> str:
    """The bot's 06:45 job: build, remember the groups (first-seen dates), send Ray the report. Returns the text."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    seen = load_seen(ctx.db)
    rep = build(ctx.db, hours, now, seen)
    text = render(rep)
    today = now.strftime("%Y-%m-%d")
    for g in rep["groups"]:
        seen.setdefault(g["key"], today)
    if len(seen) > 400:                                   # keep it small: the most recently first-seen 400
        seen = dict(sorted(seen.items(), key=lambda kv: kv[1])[-400:])
    ctx.db.kv_set(SEEN_KEY, json.dumps(seen))
    ctx.db.log_event("failure_report", source="forms",
                     data={"hours": hours, "tries": rep["tries"], "failed": rep["failed"], "sides": rep["sides"],
                           "top": [[g["key"], g["n"]] for g in rep["groups"][:10]],
                           "new": [g["key"] for g in rep["groups"] if g["new"]]})
    notifier = getattr(ctx, "notifier", None)
    if notifier and rep["tries"]:
        notifier.send(text, kind="failures")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.failure_report",
                                 description="Read-only: the last N hours' form failures, grouped by what went wrong.")
    ap.add_argument("--hours", type=int, default=24, help="how many hours back (default 24)")
    ap.add_argument("--top", type=int, default=10, help="how many groups to show (default 10)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    print(render(build(db, a.hours, seen=load_seen(db)), top=a.top))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
