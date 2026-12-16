"""Ray's Settings page in the Mini App (IMP5; Ray 16 Dec 03:36: "keep everything over to the web app ... all these
settings, add them within the web app with a settings page").

A short WHITELIST of values Ray may change himself (REGISTRY). Each one is validated against a fixed range, stored in
the table app_settings, applied to the running bot within seconds (Limits.attach_overlay in context.py; the pauses are
the existing kv flags), and logged in app_settings_log (who, when, old -> new) with a one-tap undo.

What can NOT be changed here: the rules (LOCKED: no CAPTCHA solving, no firewall/anti-spam evasion, corporate
subscribers only, the bot never replies to leads, ...). They are not in the whitelist, so nothing stored in the table
can reach them: apply() only writes the paths listed in REGISTRY. Passwords and API keys stay on the separate settings
page and are never shown here.

Notification choices (which Telegram messages ping, which arrive silently, which stay in the app only) live here too:
NOTIFY_KINDS, keys 'notify.<kind>'.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (
  key TEXT PRIMARY KEY,
  value TEXT,                          -- JSON; NULL = the file's own value
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  by TEXT
);
CREATE TABLE IF NOT EXISTS app_settings_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL DEFAULT (datetime('now')),
  key TEXT NOT NULL,
  old TEXT,                            -- JSON of the value in effect before / after (for the page)
  new TEXT,
  old_raw TEXT,                        -- what was stored before / after (null = no override), for undo
  new_raw TEXT,
  by TEXT,
  note TEXT,
  undo_of INTEGER,
  undone_by INTEGER
);
"""

MISSING = object()
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")


class SettingError(ValueError):
    pass


@dataclass(frozen=True)
class Setting:
    id: str
    label: str
    group: str
    kind: str                     # flag | bool | int | money | choice | time | days | weekday_int | member
    paths: tuple = ()             # limits paths this value is written to (store 'limits')
    kv: str | None = None         # kv flag (store 'kv': the existing pause switches)
    lo: Any = None
    hi: Any = None
    choices: tuple = ()           # ((value, label), ...)
    member: str | None = None     # kind 'member': this item in a list
    default: Any = None           # store 'app' (notifications): the value when Ray hasn't chosen
    help: str = ""
    unit: str = ""
    urgent: bool = False

    @property
    def store(self) -> str:
        return "kv" if self.kv else ("limits" if self.paths else "app")


# Which Telegram messages exist, and how they arrive by default. 'ping' = with sound, 'silent' = no sound,
# 'app' = no chat message at all (it's only in the app's Messages). Ray (03:36): urgent ones still ping.
MODES = (("ping", "Ping"), ("silent", "Silent"), ("app", "App only"))
NOTIFY_KINDS: dict[str, tuple[str, str, str]] = {      # kind: (label, default mode, page in the app)
    "reply": ("A person replied", "ping", "inbox"),
    "complaint": ("Complaint or 'remove us'", "ping", "inbox"),
    "spam_stop": ("Email or forms stopped (spam / health)", "ping", "inbox"),
    "captcha": ("CAPTCHA forms waiting for you", "ping", "assist"),
    "alert": ("Other urgent alerts", "ping", "inbox"),
    "byhand": ("Forms only you can send", "silent", "inbox"),
    "problem": ("Bot problems (live check, a job failing)", "silent", "inbox"),
    "kit": ("Reply kit (documents to forward)", "silent", "kit"),
    "warm": ("Reminders about replies", "silent", "inbox"),
    "pulse": ("Hourly pulse and midday check", "silent", "live"),
    "report": ("Daily and weekly reports", "silent", "inbox"),
    "failures": ("06:45 form failure report", "silent", "reports:failures"),
    "ai": ("AI spend warnings", "silent", "reports:ai"),
    "supply": ("Supply / forecast alerts", "silent", "reports:supply"),
    "info": ("Everything else", "silent", "inbox"),
}


def _s(*a, **k) -> Setting:
    return Setting(*a, **k)


REGISTRY: dict[str, Setting] = {s.id: s for s in [
    # ---- sending (the existing pause switches; /pause, /pause_forms in the chat still work)
    _s("pause_all", "Pause the whole bot", "Sending", "flag", kv="paused",
       help="Nothing is found, checked, sent or submitted until you switch it back. Replies and opt-outs are "
            "still read."),
    _s("pause_forms", "Pause contact forms", "Sending", "flag", kv="forms_paused",
       help="Forms stop; emails carry on. The bot also pauses forms by itself after complaints."),
    _s("pause_emails", "Pause cold emails", "Sending", "flag", kv="emails_paused",
       help="Cold emails from sales@ stop; forms carry on. Replies are still read."),
    # ---- forms
    _s("forms_target", "Daily form target", "Forms", "int", paths=(("forms", "start_per_day"),
                                                                   ("forms", "hard_cap_per_day")),
       lo=0, hi=1000, unit="accepted a day",
       help="Forms the SITE accepted (thank-you page, server OK or email back). The bot stops for the day there."),
    _s("forms_attempts", "Attempts ceiling", "Forms", "int", paths=(("forms", "max_attempts_per_day"),),
       lo=50, hi=2000, unit="tries a day",
       help="Hard limit on Send clicks a day, so failures can never spin the lane."),
    _s("repeat_set", "2-week repeat wording", "Forms", "choice", paths=(("forms", "rotation_set"),),
       choices=(("old", "Old"), ("pro", "Pro"), ("both", "Both")),
       help="Firms we wrote to before get a form again every 2 weeks: the older wording, your professional "
            "style, or both side by side."),
    _s("subject_test", "Subject line test", "Forms", "choice", paths=(("forms", "subject_set"),),
       choices=(("single", "One subject"), ("ab", "Test 2 subjects")),
       help="Where a form has a Subject box: always the same subject, or your two options side by side."),
    # ---- email (the sales@ mailbox)
    _s("email_start", "Emails a day to start", "Email", "weekday_int",
       paths=(("email", "sales_mailbox", "per_weekday"),), lo=0, hi=250, unit="a day",
       help="sales@ cold emails on each sending day before the ramp adds more."),
    _s("email_max", "Emails a day, most", "Email", "int", paths=(("email", "sales_mailbox", "max_per_day"),),
       lo=0, hi=250, unit="a day", help="The ramp never goes above this."),
    _s("email_ramp", "Ramp step", "Email", "int", paths=(("email", "sales_mailbox", "ramp_step"),),
       lo=0, hi=50, unit="more after healthy days",
       help="Added after each run of healthy days (no bounces or spam)."),
    _s("email_window_start", "Email window starts", "Email", "time", paths=(("email", "cold_window", "start"),),
       lo="06:00", hi="21:00", help="UK time."),
    _s("email_window_end", "Email window ends", "Email", "time", paths=(("email", "cold_window", "end"),),
       lo="07:00", hi="22:00", help="UK time. Emails are spread evenly across the window."),
    _s("email_days", "Email days", "Email", "days", paths=(("email", "cold_window", "days"),),
       help="Days cold emails go out."),
    _s("big_manager_blocks", "Big block manager threshold", "Email", "int",
       paths=(("email", "big_manager_min_blocks"),), lo=3, hi=500, unit="blocks",
       help="Firms managing at least this many blocks get your email instead of a form."),
    _s("fixflo_to_email", "Fixflo users get an email", "Email", "member",
       paths=(("email", "portal_users_to_email"),), member="fixflo",
       help="Firms using Fixflo for repairs get your email instead of a contact form."),
    _s("dwellant_to_email", "Dwellant users get an email", "Email", "member",
       paths=(("email", "portal_users_to_email"),), member="dwellant",
       help="Firms using Dwellant get your email instead of a contact form."),
    # ---- wording
    _s("block_count_line", "Block-count line", "Wording", "bool", paths=(("contact_rules", "block_count_line"),),
       help="\"Companies House lists N residents' block companies with you as managing agent\" where it fits."),
    _s("quotes_on", "Firm quotes", "Wording", "bool", paths=(("contact_rules", "firm_quotes"),),
       help="A line quoting the firm's own website in each message (costs AI). Off since 16 Dec."),
    # ---- AI
    _s("ai_cap", "AI monthly cap", "AI", "money", paths=(("llm", "monthly_cap_usd"),), lo=0, hi=300, unit="$ a month",
       help="All AI checks stop for the month when this is reached."),
] + [Setting(f"notify.{k}", v[0], "Notifications", "choice", choices=MODES, default=v[1], urgent=v[1] == "ping")
     for k, v in NOTIFY_KINDS.items()]}

LOCKED = (   # rules, not settings: shown read-only, never switchable (not in REGISTRY, so apply() can't reach them)
    ("CAPTCHAs are never solved by the bot", "Only you solve them, in the CAPTCHA helper. No solver services.",
     ("forms", "never_solve_captcha")),
    ("No firewall or anti-spam evasion", "No IP, browser fingerprint or user-agent changes, no fake human timing.",
     None),
    ("Corporate subscribers only (PECR)", "Limited companies and LLPs, and never anyone on the do-not-contact lists.",
     ("contact_rules", "corporate_only")),
    ("The bot never replies to leads", "Replies are yours. The bot only tells you and gets the documents ready.",
     None),
    ("Never the info@ mailbox or the 8113 number", "Outreach uses the sales@ mailbox and the 020 3290 8568 line only.",
     ("identity", "never_use")),
    ("Passwords and keys are not on this page", "They stay on the separate settings page and are never shown here.",
     None),
)


# ------------------------------------------------------------------ storage
_READY: set[str] = set()


def ensure(db) -> None:
    key = str(getattr(db, "path", id(db)))
    if key not in _READY:
        db.executescript(SCHEMA)
        _READY.add(key)


def stored(db) -> dict[str, Any]:
    """{key: value} for every override Ray has set (no row or NULL = the file's own value)."""
    out = {}
    for r in db.all("SELECT key, value FROM app_settings WHERE value IS NOT NULL"):
        try:
            out[r["key"]] = json.loads(r["value"])
        except ValueError:
            continue
    return out


def rows(db) -> list[tuple[str, Any]]:
    """The overrides that touch config/limits.yaml values (the overlay's input)."""
    try:
        return sorted((k, v) for k, v in stored(db).items() if k in REGISTRY and REGISTRY[k].store == "limits")
    except Exception:                       # table missing (read-only dashboard before the bot created it)
        return []


def rows_ro(conn) -> list[tuple[str, Any]]:
    """Same, from a raw sqlite3 connection (the dashboard's read-only one)."""
    out = []
    try:
        for r in conn.execute("SELECT key, value FROM app_settings WHERE value IS NOT NULL"):
            k = r[0]
            if k in REGISTRY and REGISTRY[k].store == "limits":
                try:
                    out.append((k, json.loads(r[1])))
                except ValueError:
                    pass
    except Exception:
        return []
    return sorted(out)


def attach_ro(limits, db_path):
    """Read-only tools (diagnostics): show the values the bot really uses, Ray's overrides included."""
    import sqlite3
    from urllib.parse import quote

    def rows_fn():
        try:
            c = sqlite3.connect(f"file:{quote(str(db_path))}?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            return []
        try:
            return rows_ro(c)
        finally:
            c.close()
    if hasattr(limits, "attach_overlay"):
        limits.attach_overlay(rows_fn, apply, every_s=30)
    return limits


# ------------------------------------------------------------------ paths
def _get(d: Any, path: tuple) -> Any:
    cur = d
    for k in path:
        try:
            cur = cur[k]
        except (KeyError, TypeError, IndexError):
            return MISSING
    return cur


def _put(d: dict, path: tuple, value: Any) -> None:
    cur = d
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value


def _base(base_get, path: tuple) -> Any:
    return base_get(*path, default=MISSING)


def available(s: Setting, base_get) -> bool:
    """Shown only when this version of the bot has the value (e.g. the email window arrives with IMP4)."""
    return s.store != "limits" or _base(base_get, s.paths[0]) is not MISSING


def apply(raw: dict, overrides: list[tuple[str, Any]]) -> None:
    """Write Ray's overrides into a plain copy of the file's values. Only REGISTRY paths; invalid values skipped."""
    for key, val in overrides:
        s = REGISTRY.get(key)
        if s is None or s.store != "limits" or _get(raw, s.paths[0]) is MISSING:
            continue
        try:
            v = validate(s, val)
        except SettingError:
            continue
        for p in s.paths:
            if _get(raw, p) is MISSING:
                continue
            if s.kind == "weekday_int":
                cur = _get(raw, p)
                if isinstance(cur, dict):
                    for day, n in list(cur.items()):
                        if int(n or 0) > 0:
                            cur[day] = v
            elif s.kind == "member":
                lst = list(_get(raw, p) or [])
                if v and s.member not in lst:
                    lst.append(s.member)
                if not v:
                    lst = [x for x in lst if x != s.member]
                _put(raw, p, lst)
            else:
                _put(raw, p, list(v) if isinstance(v, (list, tuple)) else v)


# ------------------------------------------------------------------ values
def validate(s: Setting, value: Any) -> Any:
    k = s.kind
    if k in ("flag", "bool", "member"):
        if isinstance(value, bool):
            return value
        if value in (0, 1, "0", "1", "on", "off", "true", "false"):
            return value in (1, "1", "on", "true")
        raise SettingError("Choose on or off.")
    if k in ("int", "weekday_int"):
        if isinstance(value, bool):
            raise SettingError("Enter a whole number.")
        try:
            f = float(value)
        except (TypeError, ValueError):
            raise SettingError("Enter a whole number.") from None
        if f != f or f != int(f):
            raise SettingError("Enter a whole number.")
        v = int(f)
        if not s.lo <= v <= s.hi:
            raise SettingError(f"Must be between {s.lo} and {s.hi}.")
        return v
    if k == "money":
        if isinstance(value, bool):
            raise SettingError("Enter an amount.")
        try:
            v = round(float(value), 2)
        except (TypeError, ValueError):
            raise SettingError("Enter an amount.") from None
        if v != v or not s.lo <= v <= s.hi:
            raise SettingError(f"Must be between ${s.lo} and ${s.hi}.")
        return v
    if k == "choice":
        if not isinstance(value, str) or value not in [c[0] for c in s.choices]:
            raise SettingError("Pick one of the options.")
        return value
    if k == "time":
        v = str(value or "").strip()
        if not TIME.match(v):
            raise SettingError("Use a time like 08:00.")
        if not s.lo <= v <= s.hi:
            raise SettingError(f"Must be between {s.lo} and {s.hi}.")
        return v
    if k == "days":
        if not isinstance(value, (list, tuple)) or any(isinstance(x, bool) for x in value):
            raise SettingError("Pick the days.")
        try:
            v = sorted({int(x) for x in value})
        except (TypeError, ValueError):
            raise SettingError("Pick the days.") from None
        if not v or any(d < 0 or d > 6 for d in v):
            raise SettingError("Pick at least one day.")
        return v
    raise SettingError("Unknown kind of setting.")


def base_value(s: Setting, base_get) -> Any:
    if s.store == "kv":
        return False
    if s.store == "app":
        return s.default
    v = _base(base_get, s.paths[0])
    if v is MISSING:
        return None
    if s.kind == "weekday_int":
        vals = [int(x or 0) for x in v.values()] if hasattr(v, "values") else []
        return max(vals) if vals else 0
    if s.kind == "member":
        return s.member in (v or ())
    if s.kind == "days":
        return sorted(int(x) for x in v)
    if s.kind == "money":
        return float(v)
    return v


def _raw_now(db, s: Setting) -> Any:
    """What is stored right now: the kv flag, or the override (None = no override)."""
    if s.store == "kv":
        return db.kv_get(s.kv) == "1"
    r = db.one("SELECT value FROM app_settings WHERE key=?", (s.id,))
    if not r or r["value"] is None:
        return None
    try:
        return json.loads(r["value"])
    except ValueError:
        return None


def current(db, s: Setting, base_get) -> Any:
    raw = _raw_now(db, s)
    if s.store == "kv":
        return raw
    if raw is None:
        return base_value(s, base_get)
    try:
        return validate(s, raw)
    except SettingError:
        return base_value(s, base_get)


def notify_mode(db, kind: str) -> str:
    """'ping' | 'silent' | 'app' for a kind of Telegram message."""
    kind = kind if kind in NOTIFY_KINDS else "info"
    s = REGISTRY[f"notify.{kind}"]
    try:
        ensure(db)
        raw = _raw_now(db, s)
    except Exception:
        raw = None
    return raw if raw in [m[0] for m in MODES] else s.default


def text(s: Setting | None, v: Any) -> str:
    """The value as Ray reads it."""
    if v is None:
        return "-"
    if s is None:
        return str(v)
    k = s.kind
    if k == "flag":
        return "Paused" if v else "Running"
    if k in ("bool", "member"):
        return "On" if v else "Off"
    if k == "choice":
        return dict(s.choices).get(v, str(v))
    if k == "days":
        d = list(v)
        if d == [0, 1, 2, 3, 4]:
            return "Mon-Fri"
        if d == list(range(7)):
            return "Every day"
        return ", ".join(DAYS[i] for i in d if 0 <= i <= 6)
    if k == "money":
        return f"${float(v):g}"
    if k in ("int", "weekday_int"):
        return f"{int(v)}"
    return str(v)


# ------------------------------------------------------------------ changes
def _cross_check(db, base_get, s: Setting, v: Any) -> None:
    def val(key):
        other = REGISTRY[key]
        if key == s.id:
            return v
        return current(db, other, base_get) if available(other, base_get) else None
    pairs = (("forms_target", "forms_attempts", "The daily target can't be above the attempts ceiling."),
             ("email_start", "email_max", "Emails to start can't be above the most a day."),
             ("email_window_start", "email_window_end", "The email window must start before it ends."))
    for lo_key, hi_key, msg in pairs:
        if s.id not in (lo_key, hi_key):
            continue
        a, b = val(lo_key), val(hi_key)
        if a is None or b is None:
            continue
        if (lo_key == "email_window_start" and not str(a) < str(b)) or (lo_key != "email_window_start" and a > b):
            raise SettingError(msg)


def _log(db, s: Setting, old, new, old_raw, new_raw, by: str, note: str = "", undo_of: int | None = None) -> int:
    return db.insert("INSERT INTO app_settings_log(key, old, new, old_raw, new_raw, by, note, undo_of) "
                     "VALUES (?,?,?,?,?,?,?,?)",
                     (s.id, json.dumps(old), json.dumps(new), None if old_raw is None else json.dumps(old_raw),
                      None if new_raw is None else json.dumps(new_raw), (by or "")[:80], note[:200], undo_of))


def _write(db, s: Setting, raw: Any, by: str) -> None:
    if s.store == "kv":
        db.kv_set(s.kv, "1" if raw else "0")
        return
    db.execute("INSERT INTO app_settings(key, value, updated_at, by) VALUES (?,?,datetime('now'),?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, by=excluded.by",
               (s.id, None if raw is None else json.dumps(raw), (by or "")[:80]))


def _base_getter(ctx):
    """The file's own values (Limits.base); a wrapped or fake limits object falls back to its get()."""
    b = getattr(ctx.limits, "base", None)
    return b if callable(b) else ctx.limits.get


def _get_setting(key: Any, base_get) -> Setting:
    s = REGISTRY.get(str(key or ""))
    if s is None:
        raise SettingError("That isn't a setting you can change here.")
    if not available(s, base_get):
        raise SettingError("That setting isn't in this version of the bot yet.")
    return s


def _after_change(ctx, s: Setting, old, new, by: str, log_id: int, note: str) -> None:
    ctx.db.log_event("app_setting", source="webapp",
                     data={"key": s.id, "old": old, "new": new, "by": by, "log_id": log_id, "note": note})
    if s.kv == "paused":                     # the same events /pause and /resume record
        ctx.db.log_event("paused" if new else "resumed", source="webapp")
    elif s.kv == "forms_paused":
        ctx.db.log_event("forms_paused" if new else "forms_resumed", source="webapp", data={"by": by})
    elif s.kv == "emails_paused":
        ctx.db.log_event("emails_paused" if new else "emails_resumed", source="webapp", data={"by": by})
    lim = getattr(ctx, "limits", None)
    if lim is not None and hasattr(lim, "refresh"):
        lim.refresh()                         # applies at once in this process (the overlay re-reads anyway)


def set_value(ctx, key: Any, value: Any, by: str) -> dict:
    db, base_get = ctx.db, _base_getter(ctx)
    ensure(db)
    s = _get_setting(key, base_get)
    v = validate(s, value)
    _cross_check(db, base_get, s, v)
    old, old_raw = current(db, s, base_get), _raw_now(db, s)
    if old == v and (s.store == "kv" or old_raw is not None or v == base_value(s, base_get)):
        return {"key": s.id, "changed": False, "value": v, "text": text(s, v)}
    _write(db, s, v, by)
    log_id = _log(db, s, old, v, old_raw, v, by)
    _after_change(ctx, s, old, v, by, log_id, "")
    return {"key": s.id, "changed": True, "value": v, "text": text(s, v), "log_id": log_id,
            "old_text": text(s, old), "label": s.label}


def reset(ctx, key: Any, by: str) -> dict:
    """Back to the file's own value (no override). Not for the pause switches (they have no file value)."""
    db, base_get = ctx.db, _base_getter(ctx)
    ensure(db)
    s = _get_setting(key, base_get)
    if s.store == "kv":
        raise SettingError("Switch it on or off instead.")
    old, old_raw = current(db, s, base_get), _raw_now(db, s)
    if old_raw is None:
        return {"key": s.id, "changed": False, "value": old, "text": text(s, old)}
    _write(db, s, None, by)
    new = current(db, s, base_get)
    log_id = _log(db, s, old, new, old_raw, None, by, note="back to default")
    _after_change(ctx, s, old, new, by, log_id, "back to default")
    return {"key": s.id, "changed": True, "value": new, "text": text(s, new), "log_id": log_id,
            "old_text": text(s, old), "label": s.label}


def undo(ctx, log_id: Any, by: str) -> dict:
    """Put back what was there before change #log_id, if that change is still the one in effect."""
    db, base_get = ctx.db, _base_getter(ctx)
    ensure(db)
    try:
        lid = int(log_id)
    except (TypeError, ValueError):
        raise SettingError("Unknown change.") from None
    row = db.one("SELECT * FROM app_settings_log WHERE id=?", (lid,))
    if not row:
        raise SettingError("Unknown change.")
    if row["undone_by"]:
        raise SettingError("That change was already undone.")
    s = _get_setting(row["key"], base_get)
    new_raw = json.loads(row["new_raw"]) if row["new_raw"] is not None else None
    if _raw_now(db, s) != new_raw:
        raise SettingError("It has changed again since. Undo the later change first.")
    old_raw = json.loads(row["old_raw"]) if row["old_raw"] is not None else None
    if old_raw is not None:
        try:
            old_raw = validate(s, old_raw)
        except SettingError:
            raise SettingError("The old value isn't allowed any more.") from None
    before = current(db, s, base_get)
    _write(db, s, old_raw, by)
    after = current(db, s, base_get)
    new_id = _log(db, s, before, after, new_raw, old_raw, by, note=f"undo of #{lid}", undo_of=lid)
    db.execute("UPDATE app_settings_log SET undone_by=? WHERE id=?", (new_id, lid))
    _after_change(ctx, s, before, after, by, new_id, f"undo of #{lid}")
    return {"key": s.id, "changed": True, "value": after, "text": text(s, after), "log_id": new_id,
            "old_text": text(s, before), "label": s.label}


# ------------------------------------------------------------------ the page
def _item(db, s: Setting, base_get) -> dict:
    v, d = current(db, s, base_get), base_value(s, base_get)
    out = {"id": s.id, "label": s.label, "help": s.help, "kind": s.kind, "value": v, "text": text(s, v),
           "default": d, "default_text": text(s, d), "overridden": s.store != "kv" and _raw_now(db, s) is not None,
           "unit": s.unit}
    if s.lo is not None:
        out.update(lo=s.lo, hi=s.hi)
    if s.choices:
        out["choices"] = [list(c) for c in s.choices]
    if s.urgent:
        out["urgent"] = True
    return out


def snapshot(ctx, log_n: int = 30) -> dict:
    db, base_get = ctx.db, _base_getter(ctx)
    ensure(db)
    groups: dict[str, list] = {}
    for s in REGISTRY.values():
        if available(s, base_get):
            groups.setdefault(s.group, []).append(_item(db, s, base_get))
    locked = []
    for title, words, path in LOCKED:
        on = True
        if path:
            v = ctx.limits.get(*path)
            on = bool(v) if v is not None else True
        if title.startswith("The bot never replies"):
            try:
                from .outreach_mail import replies as _r
                on = not bool(getattr(_r, "REPLIES_TO_LEADS", False))
            except Exception:
                on = True
        locked.append({"title": title, "text": words, "on": on})
    log = []
    for r in db.all("SELECT * FROM app_settings_log ORDER BY id DESC LIMIT ?", (int(log_n),)):
        s = REGISTRY.get(r["key"])
        old = json.loads(r["old"]) if r["old"] else None
        new = json.loads(r["new"]) if r["new"] else None
        can = bool(not r["undone_by"] and s is not None and available(s, base_get) and
                   _raw_now(db, s) == (json.loads(r["new_raw"]) if r["new_raw"] is not None else None))
        log.append({"id": r["id"], "ts": r["ts"], "key": r["key"], "label": s.label if s else r["key"],
                    "old": text(s, old), "new": text(s, new), "by": r["by"] or "", "note": r["note"] or "",
                    "undone": bool(r["undone_by"]), "can_undo": can})
    order = ["Sending", "Forms", "Email", "Wording", "AI", "Notifications"]
    return {"groups": [{"name": g, "items": groups[g]} for g in order if g in groups],
            "locked": locked, "log": log,
            "secrets": "Passwords, API keys and mailbox logins stay on the separate settings page."}
