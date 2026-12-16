"""Pre-send form filter and success predictor (agent 10, 16 Dec; Ray 02:11: "why are we finding leads that have
problems, can you not make filters for this?").

Last night's last 20 forms: 8 OK, 11 failed - 4 a hidden "Verification - Please confirm you're human" check after Send,
2 broken site mail, 1 404, 1 403, and only 3 our own bugs. Most failures were visible on the page or in an earlier
attempt before we sent, so this module stops them earlier and puts the 500 a day where forms work.

1. Signals (leadbot.forms.signals) are read at check time from the page the checker already loaded, and stored in
   firms.form_notes['signals']: form tool, site builder, where the form posts, background human checks, WordPress
   plugin slugs, mailto, tenant-only. at_check() adds the plugin slugs LEARNED from real "confirm you're human"
   failures (learn() below) to the human checks.

2. Hard filters (never fake, tick or answer any "I'm human" control; never change identity):
   - a human check the bot's browser won't pass (HARD_HUMAN: Turnstile, hCaptcha, invisible reCAPTCHA, CleanTalk bot
     detector, Friendly Captcha, ALTCHA, CaptchaFox, VAPTCHA, mCaptcha, MTCaptcha, learned plugins; reCAPTCHA v3 too
     once it has PROVEN near zero) -> Ray's CAPTCHA queue (channel 'assist') straight away, not the bot's lane;
   - a mailto 'form' (it only opens an email app) -> Ray's 'send by hand' list;
   - a tenant-only / room / viewing form -> only used when the site has no other form (leadbot.checker.site);
   - a firm whose form already failed with "their mail is broken" or 404 (the form posts nowhere) -> 'send by hand',
     never retried by the lane; one that failed with "please confirm you're human" -> Ray's CAPTCHA queue.
   The send gate refuses a lane form send to any firm filtered this way (kv form_filter:<id>, for 60 days); Ray's
   own CAPTCHA helper still may send to a human-check firm.

3. Predictor (job 'form_predict', nightly 02:40 UK): the real delivery rate (accepted / tried, from INV3's tracking
   columns on messages) per group - form tool, site builder, where it posts, each human check - over the last 30 days.
   A group counts once it has >= MIN_TRIES (10) tries. A firm's predicted success is its weakest group's rate
   (smoothed towards the overall rate), else the overall rate. firms.score = the checker's own score
   (firms.check_score) x predicted / overall, so the forms queue (ordered by score) takes forms likely to work first.
   A group proven near zero (< 10% over >= 20 tries) is DEMOTED: its firms go to the end of the queue (x0.01), never
   dropped.

4. Dashboard / pulse: "🧹 Filtered before sending today: 4 human-check → your CAPTCHA queue · 3 mailto/broken →
   send by hand" (event 'form_filtered').

5. Read-only report (diagnostics allowlist):  python -m leadbot.forms.prefilter --report
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from ..proof_words import dedupe_reason, join_reasons

KV_RATES = "form_success_rates"
FILTER = "form_filter:"
FILTER_DAYS = 60
MIN_TRIES = 10
DEMOTE_TRIES, DEMOTE_RATE = 20, 0.10
DEMOTE_FACTOR = 0.01
DEFAULT_RATE = 0.6              # before there is any data
SMOOTH = 5                      # pseudo-tries of the overall rate added to every group (small groups don't swing)
LEARN_DAYS = 30
BACKFILL_PER_NIGHT = 2000

HARD_HUMAN = ("turnstile", "hcaptcha", "recaptcha_invisible", "cleantalk", "friendlycaptcha", "altcha", "captchafox",
              "vaptcha", "mcaptcha", "mtcaptcha")
SOFT_HUMAN = ("recaptcha_v3",)  # common and often passes: a predictor signal; hard only once proven near zero
# plugins that are on every other WordPress site: never 'learned' as the human check
COMMON_PLUGINS = {
    "contact-form-7", "elementor", "elementor-pro", "wpforms-lite", "wpforms", "gravityforms", "ninja-forms",
    "fluentform", "fluentformpro", "formidable", "js_composer", "revslider", "woocommerce", "wordpress-seo",
    "jetpack", "wp-rocket", "litespeed-cache", "google-site-kit", "cookie-law-info", "complianz-gdpr",
    "cookie-notice", "gdpr-cookie-compliance", "wp-google-maps", "wp-smushit", "w3-total-cache", "autoptimize",
    "classic-editor", "akismet", "contact-form-7-honeypot", "really-simple-ssl", "wordfence", "duracelltomi-google-tag-manager",
    "header-footer-elementor", "essential-addons-for-elementor-lite", "elementskit-lite", "astra-sites",
    "ultimate-addons-for-gutenberg", "updraftplus", "wp-fastest-cache", "sitepress-multilingual-cms", "wp-optimize",
}
HUMAN_FAIL = re.compile(r"confirm you(?:'|’)?re human|confirm you are human|verify (?:that )?you(?:'|’)?re human|"
                        r"verify (?:that )?you are (?:a )?human|are you (?:a )?human|not a robot|human verification|"
                        r"bot verification|verification failed|spamming\W+(?:\w+\W+){0,3}?javascript", re.I)
MAIL_BROKEN = re.compile(r"mail_failed|smtp error|could not authenticate|email sending is not configured|"
                         r"mailer error|failed to send (?:your )?(?:message|email)|could not be sent|unable to send|"
                         r"message (?:was )?not sent|own mail is broken|their mail is broken|"
                         r"please (?:email|e-mail) us directly|email us directly", re.I)
NOT_FOUND = re.compile(r"\bHTTP 404\b|\bHTTP 410\b|rest_no_route|\b404 not found\b|form route missing", re.I)
LEARN_SLUG_MIN = 2              # human-check failures with the slug before it is learned
LEARN_SLUG_SHARE = 0.6          # share of tried firms with the slug that failed that way

# CONV1 (16 Dec; live 7 days: a Wix site's own form was accepted 1 time in ~40 tries - 29 ended in Wix's own
# 'Verification - Please confirm you're human' challenge after Send, which the bot never solves or gets round): a Wix
# form is a form with a human check. At check time the checker then routes it like any CAPTCHA form (email when an
# address passes the address rules, else no channel); firms already waiting in the forms lane, and firms the lane
# meets on the page, take the same route (route_wix / sweep_wix). A third-party form on a Wix site (HubSpot, Jotform,
# Formspree ...) is judged on its own. Switch: limits forms.wix_human_check (true).
WIX_CHECK = "wix_forms"
WIX_WHY = ("Wix form: Wix asks automated senders to prove they're human after Send (we never solve that; "
           "Wix forms accepted 1 of ~40 tries)")
SWEEP_WIX_KEY, SWEEP_WIX_VERSION = "sweep_wix_ran", "2026-12-16"


def wix_on(ctx) -> bool:
    try:
        v = ctx.limits.get("forms", "wix_human_check", default=True)
    except (TypeError, AttributeError):
        return True
    return v is not False and str(v).strip().lower() not in ("false", "no", "off", "0")


def wix_form(sig: dict | None, tool: str | None = None) -> bool:
    """The form is Wix's own: the form tool says Wix, or the site is built in Wix and no other form tool is named."""
    sig = sig or {}
    t = tool or sig.get("tool")
    if t == "Wix":
        return True
    return sig.get("builder") == "wix" and t in (None, "", "custom")


def wix_live(page, form: dict) -> bool:
    """The form on the page the lane just loaded is a Wix form (the same reading as ack_predict.before_click)."""
    from .ack_predict import SIGNALS_JS, detect_tool
    try:
        sig = page.frames[0].evaluate(SIGNALS_JS, 0) or {}
        sig["frame_url"] = page.frames[form["frame"]].url if form.get("frame") else ""
    except Exception:                                            # noqa: BLE001 - can't read it: not Wix
        return False
    return detect_tool(form, sig) == "Wix"


def _wix_notes(notes: dict | None) -> dict:
    notes = dict(notes or {})
    sig = dict(_signals(notes))
    if sig or notes.get("signals") is not None:
        sig["human_check"] = sorted(set(sig.get("human_check") or []) | {WIX_CHECK})
        notes["signals"] = sig
    return {**notes, "captcha": True, "usable": False,
            "human_check": sorted(set(notes.get("human_check") or []) | {WIX_CHECK}),
            "captcha_kind": sorted(set(notes.get("captcha_kind") or []) | {"human check"}),
            "captcha_signals": list(dict.fromkeys(list(notes.get("captcha_signals") or []) + ["Wix form verification"]))[:8]}


def route_wix(ctx, firm, notes: dict | None, why: str = WIX_WHY) -> str:
    """A Wix form, never pressed: the form is marked as one with a human check and the firm takes the normal route of
    a CAPTCHA form - Ray's CAPTCHA queue only while he has it on; else the email lane when the firm has an address
    that passes the checks (contact_sendable; the email lane's own limits and gates apply); else no channel. A firm
    already contacted only leaves the form rotation (its channel is never touched). The send gate refuses a lane form
    send to it (kv form_filter, kind human_check). -> 'assist' | 'email' | 'none' | 'rotation'."""
    db, fid = ctx.db, firm["id"]
    today = ctx.now().date()
    notes = _wix_notes(notes if notes is not None else _notes_of(firm))
    db.execute("UPDATE firms SET form_notes=?, updated_at=datetime('now') WHERE id=?", (json.dumps(notes), fid))
    db.kv_set(f"{FILTER}{fid}", json.dumps({"kind": "human_check", "why": why[:160], "at": today.isoformat(),
                                            "until": (today + timedelta(days=FILTER_DAYS)).isoformat()}))
    if firm["status"] != "verified":
        db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (fid,))
        to = "rotation"
    else:
        try:
            from leadbot.assist.core import is_on
            assist = bool(is_on(ctx))
        except Exception:                                        # noqa: BLE001
            assist = False
        to = "assist" if assist else "none"
        if not assist:
            try:
                from leadbot.checker.check import contact_sendable
                if any(contact_sendable(ctx, c) for c in db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 "
                                                                "ORDER BY is_generic, id", (fid,))):
                    to = "email"
            except Exception as e:                               # noqa: BLE001 - no address -> no channel
                import logging
                logging.getLogger(__name__).warning("wix route for firm %s: %s", fid, e)
        db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?", (to, fid))
    db.log_event("form_filtered", fid, "prefilter", {"kind": "human_check", "why": why[:160], "wix": True, "to": to})
    return to


def _notes_of(firm) -> dict:
    try:
        return json.loads(firm["form_notes"] or "{}") or {}
    except (ValueError, TypeError, KeyError, IndexError):
        return {}


def sweep_wix(ctx) -> dict:
    """Verified firms still waiting in the forms lane with a Wix form (the checker's stored signals, or the form tool
    an earlier try read on their page), and verified firms parked on no channel only because their Wix form showed
    its human check after Send: the normal CAPTCHA-form route (route_wix). Nothing is sent from here."""
    out = {"assist": 0, "email": 0, "none": 0, "rotation": 0}
    if not wix_on(ctx):
        return out
    rows = ctx.db.all(
        "SELECT f.*, (SELECT m.form_tool FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND "
        "m.form_tool IS NOT NULL ORDER BY m.id DESC LIMIT 1) AS last_tool FROM firms f WHERE f.status='verified' AND "
        "f.channel IN ('form','none') AND (f.form_notes LIKE '%wix%' OR f.form_notes LIKE '%Wix%' OR EXISTS ("
        "SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND m.form_tool='Wix'))")
    for f in rows:
        notes = _notes_of(f)
        if not wix_form(_signals(notes), f["last_tool"] if f["last_tool"] == "Wix" else None):
            continue
        if f["channel"] == "none":
            d = filtered(ctx.db, f["id"]) or {}
            # only firms whose ONE known block is the human check after Send (never a broken / firewall / mailto form)
            human = d.get("kind") == "human_check" or bool(HUMAN_FAIL.search(str(notes.get("captcha_refused") or "")))
            if not human or (d.get("kind") not in (None, "human_check")) or WIX_CHECK in (notes.get("human_check") or []):
                continue
            if (notes.get("form_problem") or notes.get("blocked") or notes.get("no_solicitation")
                    or notes.get("resident_repair_form") or notes.get("careers")):
                continue
        out[route_wix(ctx, f, notes)] += 1
    return out


def sweep_wix_once(ctx) -> dict | None:
    """sweep_wix once after this release (the nightly job keeps it up after that). Never twice."""
    if getattr(ctx, "dry_run", False) or ctx.db.kv_get(SWEEP_WIX_KEY) == SWEEP_WIX_VERSION:
        return None
    ctx.db.kv_set(SWEEP_WIX_KEY, SWEEP_WIX_VERSION)
    out = sweep_wix(ctx)
    ctx.db.log_event("wix_swept", None, "prefilter", out)
    return out


# ---------------------------------------------------------------- schema
def ensure_columns(db) -> None:
    have = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    for col, typ in (("check_score", "REAL"), ("form_pred", "REAL"), ("form_pred_why", "TEXT")):
        if col not in have:
            db.execute(f"ALTER TABLE firms ADD COLUMN {col} {typ}")


# ---------------------------------------------------------------- learned rates
def rates(db) -> dict:
    try:
        return json.loads(db.kv_get(KV_RATES) or "{}") or {}
    except (ValueError, TypeError):
        return {}


def learned_slugs(db) -> tuple:
    return tuple(rates(db).get("learned_slugs") or ())


def hard_human_keys(ctx) -> set:
    """Human checks that send a form to Ray's CAPTCHA queue. Tunable forms_filter.hard_human replaces the built-in
    list; learned plugin slugs and soft checks proven near zero are always added."""
    r = rates(ctx.db)
    try:
        cfg = (ctx.tunables.get("forms_filter", "hard_human", default=None) or None)
    except Exception:                                            # noqa: BLE001
        cfg = None
    base = tuple(str(x) for x in cfg) if cfg else HARD_HUMAN
    keys = set(base) | {f"plugin:{s}" for s in r.get("learned_slugs") or ()}
    keys |= {k for k in SOFT_HUMAN if f"hc:{k}" in set(r.get("demoted") or ())}     # proven near zero
    return keys


def _signals(notes: dict | None) -> dict:
    s = (notes or {}).get("signals")
    return s if isinstance(s, dict) else {}


def groups_of(sig: dict, tool: str | None = None) -> list[str]:
    out = []
    t = tool or sig.get("tool")
    if t:
        out.append(f"tool:{t}")
    if sig.get("builder"):
        out.append(f"builder:{sig['builder']}")
    ah = sig.get("action_host")
    if ah:
        out.append("posts:" + (ah if ah in ("own", "js", "mailto") else "third-party"))
    out += [f"hc:{h}" for h in sig.get("human_check") or []]
    if sig.get("tenant_only"):
        out.append("form:tenant-only")
    return out


# ---------------------------------------------------------------- at check time
def at_check(ctx, firm_id: int, notes: dict) -> dict:
    """Called by the checker right after the form is chosen. Adds learned human checks; marks human-check and mailto
    forms so the channel goes to Ray's CAPTCHA queue / Ray's by-hand list instead of the bot's lane."""
    if not notes:
        return notes
    sig = _signals(notes)
    if not sig:
        return notes
    slugs = set(learned_slugs(ctx.db))
    extra = [f"plugin:{p}" for p in sig.get("plugins") or [] if p in slugs]
    if extra:
        sig = {**sig, "human_check": sorted(set(sig.get("human_check") or []) | set(extra))}
        notes = {**notes, "signals": sig}
    if wix_on(ctx) and wix_form(sig):           # CONV1: a Wix form shows Wix's own human check after Send
        sig = {**sig, "human_check": sorted(set(sig.get("human_check") or []) | {WIX_CHECK})}
        notes = {**notes, "signals": sig}
    hard = sorted(set(sig.get("human_check") or []) & (hard_human_keys(ctx) | ({WIX_CHECK} if wix_on(ctx) else set())))
    if sig.get("mailto"):
        notes = {**notes, "mailto": True}
    if hard and notes.get("form_kind", "general") in ("general", "unknown"):
        kinds = sorted(set(notes.get("captcha_kind") or []) | {"human check"})
        notes = {**notes, "human_check": hard, "captcha": True, "captcha_kind": kinds}
    return notes


def channel_for(notes: dict, ctx=None) -> str | None:
    """'ray' for a mailto form (Ray's by-hand list, when it is on); None otherwise (the checker decides as usual)."""
    if ctx is not None:
        from . import by_hand
        if not by_hand.enabled(ctx.limits):
            return None
    return "ray" if (notes or {}).get("mailto") else None


def score_for(ctx, base: float, notes: dict | None, tool: str | None = None) -> tuple[float, float, str]:
    """(score for the forms queue, predicted success 0..1, why) from the checker's own score."""
    pred, why, demoted = predict(ctx, _signals(notes), tool)
    overall = float((rates(ctx.db).get("overall") or {}).get("rate") or DEFAULT_RATE) or DEFAULT_RATE
    factor = DEMOTE_FACTOR if demoted else min(2.0, max(0.05, pred / overall))
    return round(float(base or 0) * factor, 4), round(pred, 3), why


def predict(ctx_or_none, sig: dict, tool: str | None = None, learned: dict | None = None) -> tuple[float, str, bool]:
    """(predicted delivery rate, why, demoted). The weakest group with enough tries decides."""
    r = learned if learned is not None else rates(ctx_or_none.db) if ctx_or_none is not None else {}
    overall = float((r.get("overall") or {}).get("rate") or DEFAULT_RATE)
    groups = r.get("groups") or {}
    demoted = set(r.get("demoted") or ())
    best: tuple[float, str] | None = None
    for g in groups_of(sig or {}, tool):
        d = groups.get(g)
        if not d or int(d.get("n", 0)) < MIN_TRIES:
            continue
        sm = (float(d.get("ok", 0)) + overall * SMOOTH) / (float(d["n"]) + SMOOTH)
        if best is None or sm < best[0]:
            best = (sm, f"{g}: {d.get('ok', 0)}/{d['n']} accepted")
    is_demoted = any(g in demoted for g in groups_of(sig or {}, tool))
    if best is None:
        return overall, ("overall rate" if r else "no data yet"), is_demoted
    return best[0], best[1], is_demoted


# ---------------------------------------------------------------- filters on real results
def filtered(db, firm_id: int, today: str | None = None) -> dict | None:
    raw = db.kv_get(f"{FILTER}{firm_id}")
    if not raw:
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    if today and d.get("until") and d["until"] < today:
        return None
    return d


def gate_block(ctx, firm_id: int, assist: bool = False) -> str | None:
    """For the send gate: why the bot's lane must not send this form (None = fine). Ray's CAPTCHA helper (assist)
    may still send to a human-check firm, never to a broken / mailto one."""
    d = filtered(ctx.db, firm_id, ctx.now().date().isoformat())
    if not d:
        return None
    if assist and d.get("kind") == "human_check":
        return None
    from . import by_hand
    tail = " (Ray's send-by-hand list)" if by_hand.enabled(ctx.limits) else ""
    return {"human_check": "needs a human check (Ray's CAPTCHA queue, not the bot)",
            "mailto": "the form only opens an email app" + tail,
            "broken": "their own form mail is broken" + tail,
            "notfound": "their form posts to a page that doesn't exist" + tail,
            }.get(d.get("kind"), "filtered before sending") + f" - {dedupe_reason(d.get('why', ''))}"[:120]


def _by_hand(ctx, firm, why: str) -> None:
    """Ray's 'send by hand' list (agent 2's leadbot.forms.by_hand when present; the same ray_queue row otherwise)."""
    try:
        from . import by_hand                                    # noqa: F401 - agent 2 (merged through INV1)
        by_hand.add(ctx, firm, why, firm["form_url"], None)
        return
    except ImportError:
        pass
    db = ctx.db
    if db.one("SELECT 1 FROM ray_queue WHERE kind='form_by_hand' AND firm_id=? AND status='open'", (firm["id"],)):
        return
    db.execute("INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES ('form_by_hand',?,?,?,?)",
               (firm["id"], f"Send by hand: {firm['name']}", json.dumps({"why": why[:240], "message_id": None,
                                                                          "emails": []}), firm["form_url"]))
    db.log_event("form_by_hand_added", firm["id"], "forms", {"why": why[:120]})


def mark(ctx, firm, kind: str, why: str) -> bool:
    """Filter one firm (kind human_check | mailto | broken | notfound). Idempotent. Returns True if newly filtered."""
    db, today = ctx.db, ctx.now().date()
    old = filtered(db, firm["id"], today.isoformat())
    if old and old.get("kind") == kind:
        return False
    db.kv_set(f"{FILTER}{firm['id']}", json.dumps({"kind": kind, "why": why[:160], "at": today.isoformat(),
                                                   "until": (today + timedelta(days=FILTER_DAYS)).isoformat()}))
    if kind == "human_check":
        try:
            notes = json.loads(firm["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        kinds = sorted(set(notes.get("captcha_kind") or []) | {"human check"})
        notes = {**notes, "captcha": True, "captcha_kind": kinds, "human_check": notes.get("human_check") or ["after Send"]}
        try:                                     # Ray 16 Dec 04:57: no CAPTCHA queue - skip the form instead
            from leadbot.assist.core import queue_allowed
            to = "assist" if queue_allowed(ctx) else "none"
        except Exception:                        # noqa: BLE001
            to = "assist"
        db.execute("UPDATE firms SET form_notes=?, channel=CASE WHEN channel='form' THEN ? ELSE channel END, "
                   "updated_at=datetime('now') WHERE id=?", (json.dumps(notes), to, firm["id"]))
    else:
        from . import by_hand
        to = "ray" if by_hand.enabled(ctx.limits) else "none"      # list off (Ray 16 Dec): form marked broken
        db.execute("UPDATE firms SET channel=CASE WHEN channel IN ('form','assist') THEN ? ELSE channel END, "
                   "updated_at=datetime('now') WHERE id=?", (to, firm["id"]))
        _by_hand(ctx, firm, why)
    db.log_event("form_filtered", firm["id"], "prefilter", {"kind": kind, "why": why[:160]})
    return True


def after_verify(ctx, firm_id: int) -> str | None:
    """The checker verified a firm: file its check-time filter (mailto -> by hand, human check -> Ray's CAPTCHA queue)."""
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if not firm:
        return None
    try:
        notes = json.loads(firm["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return None
    if notes.get("mailto") and firm["channel"] == "ray":
        mark(ctx, firm, "mailto", "the contact form only opens an email app (mailto)")
        return "mailto"
    if notes.get("human_check") and firm["channel"] in ("assist", "form"):
        mark(ctx, firm, "human_check", "human check on the form page: " + ", ".join(notes["human_check"])[:100])
        return "human_check"
    return None


def sweep_failures(ctx, hours: int = 72) -> dict:
    """Recent lane forms that failed with 'confirm you're human', their mail broken, or a 404: filter those firms."""
    out = {"human_check": 0, "broken": 0, "notfound": 0}
    rows = ctx.db.all(
        "SELECT m.id, m.firm_id, m.blocked_reason, m.proof_text, m.proof_net, "
        "COALESCE(m.blocked_reason,'') || ' ' || COALESCE(m.proof_text,'') || ' ' || "
        "COALESCE(m.proof_net,'') AS txt FROM messages m WHERE m.channel='form' AND m.status IN ('failed','blocked') "
        "AND COALESCE(m.variant,'') NOT IN ('assist','by_hand') AND m.created_at >= datetime('now', ?) "
        "ORDER BY m.id", (f"-{int(hours)} hours",))
    for r in rows:
        txt = r["txt"] or ""
        kind = "human_check" if HUMAN_FAIL.search(txt) else "broken" if MAIL_BROKEN.search(txt) else \
            "notfound" if NOT_FOUND.search(txt) else None
        if not kind:
            continue
        firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (r["firm_id"],))
        # the reason for Ray: each part once (the reason and the network note are often the same sentence)
        why = join_reasons(r["blocked_reason"], r["proof_text"], r["proof_net"])
        if firm and firm["status"] in ("verified", "contacted") and mark(ctx, firm, kind, why[:160]):
            out[kind] += 1
    return out


# ---------------------------------------------------------------- nightly learning
TRIED = ("attempted", "populated", "submitted", "no_effect", "unknown", "accepted", "rejected")


def _tried_rows(db, days: int) -> list:
    have = {r["name"] for r in db.all("PRAGMA table_info(messages)")}
    if "track_state" not in have:
        return []
    tool = "COALESCE(m.provider, m.form_tool)" if "form_tool" in have else "m.provider"
    q = ",".join("?" * len(TRIED))
    return db.all(
        f"SELECT m.firm_id, m.track_state, {tool} AS tool, COALESCE(m.blocked_reason,'') || ' ' || "
        f"COALESCE(m.proof_text,'') AS txt, f.form_notes FROM messages m JOIN firms f ON f.id=m.firm_id "
        f"WHERE m.channel='form' AND m.track_state IN ({q}) AND COALESCE(m.variant,'') NOT IN ('assist','by_hand') "
        f"AND m.created_at >= datetime('now', ?)", (*TRIED, f"-{int(days)} days"))


def learn(ctx, days: int = LEARN_DAYS) -> dict:
    """Delivery rate per group, demoted groups, and human-check plugin slugs learned from real failures."""
    rows = _tried_rows(ctx.db, days)
    n = ok = 0
    groups: dict[str, list[int]] = {}
    slug_tried: dict[str, int] = {}
    slug_human: dict[str, int] = {}
    for r in rows:
        try:
            notes = json.loads(r["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        sig = _signals(notes)
        good = r["track_state"] == "accepted"
        n += 1
        ok += good
        for g in groups_of(sig, r["tool"]):
            c = groups.setdefault(g, [0, 0])
            c[0] += 1
            c[1] += good
        human = bool(HUMAN_FAIL.search(r["txt"] or ""))
        for s in set(sig.get("plugins") or []):
            if s in COMMON_PLUGINS:
                continue
            slug_tried[s] = slug_tried.get(s, 0) + 1
            slug_human[s] = slug_human.get(s, 0) + human
    overall = {"n": n, "ok": ok, "rate": round(ok / n, 3) if n else DEFAULT_RATE}
    g_out = {g: {"n": c[0], "ok": c[1], "rate": round(c[1] / c[0], 3)} for g, c in groups.items()}
    demoted = sorted(g for g, d in g_out.items() if d["n"] >= DEMOTE_TRIES and d["rate"] < DEMOTE_RATE)
    slugs = sorted(s for s, h in slug_human.items()
                   if h >= LEARN_SLUG_MIN and h / max(1, slug_tried[s]) >= LEARN_SLUG_SHARE)
    res = {"at": ctx.now().isoformat(), "days": days, "overall": overall, "groups": g_out, "demoted": demoted,
           "learned_slugs": slugs, "min_tries": MIN_TRIES}
    ctx.db.kv_set(KV_RATES, json.dumps(res))
    return res


def backfill_signals(ctx, limit: int = BACKFILL_PER_NIGHT) -> int:
    """Firms in the lane checked before signals existed: read their form page from the fetcher's cache (no request)."""
    from . import signals as SG
    n = 0
    rows = ctx.db.all("SELECT id, form_url, form_notes FROM firms WHERE status IN ('verified','contacted') AND "
                      "form_url IS NOT NULL AND (form_notes IS NULL OR json_extract(form_notes, '$.signals') IS NULL) "
                      "ORDER BY COALESCE(score, 0) DESC LIMIT ?", (int(limit),))
    fetcher = getattr(ctx, "fetcher", None)
    for r in rows:
        try:
            path = fetcher._cache_path(r["form_url"]) if fetcher else None
            if not path or not path.exists():
                continue
            html = json.loads(path.read_text()).get("text") or ""
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "lxml")
            forms = [f for f in soup.find_all("form") if f.find("textarea") is not None] or soup.find_all("form")
            sig = SG.form_signals(soup, forms[0] if forms else None, r["form_url"], html=html)
            notes = json.loads(r["form_notes"] or "{}") or {}
            ctx.db.execute("UPDATE firms SET form_notes=? WHERE id=?", (json.dumps({**notes, "signals": sig}), r["id"]))
            n += 1
        except Exception:                                        # noqa: BLE001 - one bad cache file never stops it
            continue
    return n


def apply_scores(ctx) -> dict:
    """Re-order the forms queue: score = check_score x predicted / overall (demoted groups x0.01)."""
    ensure_columns(ctx.db)
    out = {"firms": 0, "demoted": 0}
    rows = ctx.db.all("SELECT id, score, check_score, form_notes FROM firms WHERE status IN ('verified','contacted') "
                      "AND COALESCE(channel,'') IN ('form','assist')")
    learned = rates(ctx.db)
    overall = float((learned.get("overall") or {}).get("rate") or DEFAULT_RATE) or DEFAULT_RATE
    for r in rows:
        base = r["check_score"] if r["check_score"] is not None else r["score"]
        if base is None:
            continue
        try:
            notes = json.loads(r["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        pred, why, demoted = predict(None, _signals(notes), None, learned)
        factor = DEMOTE_FACTOR if demoted else min(2.0, max(0.05, pred / overall))
        ctx.db.execute("UPDATE firms SET check_score=?, score=?, form_pred=?, form_pred_why=? WHERE id=?",
                       (base, round(float(base) * factor, 4), round(pred, 3), why[:120], r["id"]))
        out["firms"] += 1
        out["demoted"] += demoted
    return out


def nightly(ctx) -> dict:
    """Job 'form_predict': back-fill signals, sweep failures, learn rates, re-order the queue."""
    out = {"backfilled": backfill_signals(ctx), "filtered": sweep_failures(ctx, hours=72)}
    try:
        out["wix"] = sweep_wix(ctx)             # CONV1: Wix forms take the CAPTCHA-form route (after sweep_failures)
    except Exception:                           # noqa: BLE001 - never stops the nightly job
        out["wix"] = "error"
    learned = learn(ctx)
    out["tried"] = learned["overall"]["n"]
    out["demoted_groups"] = learned["demoted"]
    out["learned_slugs"] = learned["learned_slugs"]
    out.update(apply_scores(ctx))
    ctx.db.log_event("form_predict", source="prefilter", data=out)
    return out


# ---------------------------------------------------------------- words for Ray
def filtered_today(db, since_utc: str) -> dict:
    rows = db.all("SELECT data FROM events WHERE type='form_filtered' AND ts >= ?", (since_utc,))
    c = {"human_check": 0, "mailto": 0, "broken": 0, "notfound": 0}
    for r in rows:
        try:
            k = (json.loads(r[0] or "{}") or {}).get("kind")
        except (ValueError, TypeError):
            continue
        if k in c:
            c[k] += 1
    return c


def filtered_line(db, since_utc: str, hand_on: bool = True) -> str | None:
    c = filtered_today(db, since_utc)
    hand = c["mailto"] + c["broken"] + c["notfound"]
    if not (c["human_check"] or hand):
        return None
    return (f"Filtered before sending today: {c['human_check']} human-check → your CAPTCHA queue · "
            f"{hand} mailto/broken → " + ("send by hand" if hand_on else "skipped (their form doesn't work)"))


def report(db) -> str:
    r = rates(db)
    lines = ["Form success predictor (accepted ÷ tried, last 30 days)"]
    if not r:
        lines.append("No rates learned yet (job 'form_predict' runs nightly at 02:40 UK).")
    else:
        o = r.get("overall") or {}
        lines.append(f"Overall: {o.get('ok', 0)}/{o.get('n', 0)} accepted ({float(o.get('rate') or 0):.0%}) · "
                     f"learned {str(r.get('at', ''))[:16]}")
        groups = sorted((r.get("groups") or {}).items(), key=lambda kv: (-kv[1]["n"], kv[0]))
        for g, d in groups[:30]:
            flag = " ⬇ demoted (end of queue)" if g in set(r.get("demoted") or ()) else \
                "" if d["n"] >= MIN_TRIES else " (too few tries yet)"
            lines.append(f"  {g}: {d['ok']}/{d['n']} = {d['rate']:.0%}{flag}")
        if r.get("learned_slugs"):
            lines.append("Human-check plugins learned from 'confirm you're human' failures: "
                         + ", ".join(r["learned_slugs"]))
    try:
        n = db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'form_filter:%'", default=0)
        kinds = {}
        for row in db.all("SELECT value FROM kv WHERE key LIKE 'form_filter:%'"):
            k = (json.loads(row["value"] or "{}") or {}).get("kind", "?")
            kinds[k] = kinds.get(k, 0) + 1
        lines.append(f"Firms filtered before sending: {n} (" + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))
                     + ")" if n else "Firms filtered before sending: none yet")
        q = db.all("SELECT form_pred_why AS why, COUNT(*) n FROM firms WHERE status IN ('verified','contacted') AND "
                   "channel='form' AND form_pred IS NOT NULL GROUP BY why ORDER BY n DESC LIMIT 6")
        if q:
            lines.append("Forms queue, what decides each firm's place: " + "; ".join(f"{x['why']} ({x['n']})" for x in q))
    except Exception:                                            # noqa: BLE001 - columns not there yet
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.prefilter",
                                 description="Read-only: the form success predictor's learned rates and filters.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
