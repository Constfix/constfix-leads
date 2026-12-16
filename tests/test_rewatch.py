"""Agent 10 (idea #7): firms set aside 60+ days ago for a CAPTCHA or no contact form get one cheap look; a plain form
now sends them back to the checker (and out of Ray's CAPTCHA queue). No network: guess._get / _robots_ok patched."""
import json
from datetime import datetime

import pytest

from leadbot import supply as S
from leadbot.audit import RODB
from leadbot.context import UK
from leadbot.finder import ctlog as C
from leadbot.finder import guess
from leadbot.finder import rewatch as R

PLAIN = ("<html><body><form action='/send' method='post'><input name='name'><input name='email'>"
         "<textarea name='message'></textarea><button>Send</button></form></body></html>")
CAPTCHA = ("<html><head><script src='https://www.google.com/recaptcha/api.js'></script></head><body>"
           "<form action='/send' method='post'><input name='email'><textarea name='message'></textarea>"
           "<div class='g-recaptcha' data-sitekey='6LcXXXX'></div><button>Send</button></form></body></html>")
NOFORM = "<html><body><p>Call us on 020 7946 0000</p></body></html>"
NO_FORM = "no usable form without CAPTCHA, no email (no contact form found)"
HAS_CAP = "no usable form without CAPTCHA, no email (form has a CAPTCHA: recaptcha)"


@pytest.fixture
def rctx(ctx):
    ctx.now = lambda: datetime(2026, 12, 16, 3, 0, tzinfo=UK)
    return ctx


def firm(ctx, name, status="rejected", reason=NO_FORM, channel=None, days=70, notes=None, form_url=None):
    dom = name.lower().replace(" ", "") + ".co.uk"
    cur = ctx.db.execute(
        "INSERT INTO firms(name, domain, website, source, status, reject_reason, channel, form_url, form_notes, "
        "checked_at, score) VALUES (?,?,?,?,?,?,?,?,?, datetime('now', ?), 0.4)",
        (name, dom, f"https://{dom}/", "test", status, reason, channel, form_url,
         json.dumps(notes) if notes else None, f"-{days} days"))
    return cur.lastrowid


class Web:
    """url -> (status, html); robots per host."""

    def __init__(self, monkeypatch, pages, robots_no=()):
        self.pages, self.calls = pages, []
        monkeypatch.setattr(guess, "_get", self.get)
        monkeypatch.setattr(guess, "_robots_ok", lambda client, base, ua, t: not any(h in base for h in robots_no))

    def get(self, client, url, timeout):
        self.calls.append(url)
        hit = self.pages.get(url)
        if hit is None:
            return guess.Fetched(url, url, 404, "not found")
        if hit == "down":
            return None
        return guess.Fetched(url, url, hit[0], hit[1])


def test_classify_html_uses_the_forms_lane_classifier():
    assert R.classify_html(PLAIN) == "plain"
    assert R.classify_html(CAPTCHA) == "captcha"
    assert R.classify_html(NOFORM) == "none"
    assert R.classify_html("") is None
    two = PLAIN.replace("</body>", CAPTCHA.split("<body>")[1])
    assert R.classify_html(two) == "plain"           # one of two forms is plain


def test_who_is_looked_at(rctx):
    keep = {
        "nf": firm(rctx, "Nf Lettings"),
        "cap": firm(rctx, "Cap Lettings", reason=HAS_CAP),
        "assist": firm(rctx, "Assist Lettings", status="verified", reason=None, channel="assist",
                       notes={"captcha": True}),
        "ray": firm(rctx, "Ray Lettings", status="verified", reason=None, channel="ray", notes={"captcha": True}),
        "email_cap": firm(rctx, "Emailcap Lettings", status="verified", reason=None, channel="email",
                          notes={"captcha": True}),
    }
    skip = {
        "recent": firm(rctx, "Recent Lettings", days=30),
        "no_sales": firm(rctx, "Nosales Lettings", reason="no usable form without CAPTCHA, no email (site says no "
                                                        "sales approaches)"),
        "other_reason": firm(rctx, "Pecr Lettings", reason="not confirmed corporate"),
        "contacted": firm(rctx, "Contacted Lettings", status="contacted", reason=None, channel="assist",
                          notes={"captcha": True}),
        "dnc": firm(rctx, "Dnc Lettings", status="dnc"),
        "email_plain": firm(rctx, "Emailok Lettings", status="verified", reason=None, channel="email"),
        "suppressed": firm(rctx, "Supp Lettings"),
        "drafted": firm(rctx, "Draft Lettings"),
        "claimed": firm(rctx, "Claimed Lettings", status="verified", reason=None, channel="assist",
                        notes={"captcha": True}),
        "stamped": firm(rctx, "Stamped Lettings"),
    }
    rctx.db.execute("INSERT INTO suppression(kind, value, reason, source) VALUES ('domain','supplettings.co.uk','x','t')")
    rctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?, 'form', 'first', 'x', "
                    "'drafted')", (skip["drafted"],))
    from leadbot.assist.core import claim
    assert claim(rctx, skip["claimed"], "edge", "job1")
    rctx.db.kv_set(f"rewatch:{skip['stamped']}", "2027-02-01")
    got = {r["id"] for r in R.candidates(rctx, 100)}
    assert got == set(keep.values())
    assert R.due_count(rctx.db) >= len(keep)


def test_plain_form_now_back_to_the_checker_and_out_of_rays_queue(rctx, monkeypatch):
    a = firm(rctx, "Alpha Lettings")
    b = firm(rctx, "Bravo Lettings", status="verified", reason=None, channel="assist", notes={"captcha": True},
             form_url="https://bravolettings.co.uk/get-in-touch")
    c = firm(rctx, "Charlie Lettings", reason=HAS_CAP)
    d = firm(rctx, "Delta Lettings")
    e = firm(rctx, "Echo Lettings")
    Web(monkeypatch, {
        "https://alphalettings.co.uk/contact-us": (200, PLAIN),
        "https://bravolettings.co.uk/get-in-touch": (200, PLAIN),          # the stored form address is read first
        "https://charlielettings.co.uk/contact": (200, CAPTCHA),
        "https://deltalettings.co.uk/contact": (403, "Access denied"),
        "https://echolettings.co.uk/contact": "down", "https://echolettings.co.uk/contact-us": "down",
    })
    out = R.run(rctx)
    assert (out["looked"], out["plain"], out["captcha"], out["blocked"], out["unknown"]) == (5, 2, 1, 1, 1)
    assert out["requeued"] == 2 and out["from_ray_queue"] == 1
    fa = rctx.db.one("SELECT * FROM firms WHERE id=?", (a,))
    assert fa["status"] == "found" and fa["reject_reason"] is None and fa["score"] == pytest.approx(0.7)
    fb = rctx.db.one("SELECT status, channel FROM firms WHERE id=?", (b,))
    assert fb["status"] == "found"                         # no longer offered in Ray's CAPTCHA queue
    from leadbot.assist import core as AC
    assert all(r["id"] != b for r in AC.ready_rows(rctx))
    assert rctx.db.one("SELECT status FROM firms WHERE id=?", (c,))["status"] == "rejected"
    assert rctx.db.kv_get(f"rewatch:{c}") == "2027-02-14"                   # again in 60 days
    assert rctx.db.kv_get(f"rewatch:{d}") == R.NEVER                         # turned us away: never again
    assert rctx.db.kv_get(f"rewatch:{e}") == "2026-12-23"                   # couldn't load: 7 days
    ev = rctx.db.all("SELECT firm_id FROM events WHERE type='rewatch_plain'")
    assert {r["firm_id"] for r in ev} == {a, b}
    assert R.run(rctx)["looked"] == 0                       # all stamped (a, b are 'found' now)


def test_robots_no_is_never_looked_at_again(rctx, monkeypatch):
    f = firm(rctx, "Robot Lettings")
    web = Web(monkeypatch, {"https://robotlettings.co.uk/contact": (200, PLAIN)}, robots_no=("robotlettings",))
    out = R.run(rctx)
    assert out["blocked"] == 1 and web.calls == [] and rctx.db.kv_get(f"rewatch:{f}") == R.NEVER


def test_only_the_firms_own_site_is_read(rctx, monkeypatch):
    firm(rctx, "Own Lettings", status="verified", reason=None, channel="assist", notes={"captcha": True},
         form_url="https://forms.example-builder.com/abc")
    web = Web(monkeypatch, {})
    R.run(rctx)
    assert web.calls == ["https://ownlettings.co.uk/contact", "https://ownlettings.co.uk/contact-us"]


def test_daily_cap_and_per_run(rctx, monkeypatch):
    for i in range(7):
        firm(rctx, f"Cap{i} Lettings")
    Web(monkeypatch, {})
    real = R._cfg
    monkeypatch.setattr(R, "_cfg", lambda c, k, d: {"per_day": 5, "per_run": 3}.get(k, real(c, k, d)))
    assert R.run(rctx)["looked"] == 3
    out = R.run(rctx)
    assert out["looked"] == 2 and out["left_today"] == 0
    assert R.run(rctx)["looked"] == 0                       # cap reached today
    rctx.now = lambda: datetime(2026, 12, 17, 3, 0, tzinfo=UK)
    assert R.run(rctx)["looked"] == 2                       # next day: the two left


def test_paused_or_off_does_nothing(rctx, monkeypatch):
    firm(rctx, "Off Lettings")
    web = Web(monkeypatch, {})
    rctx.db.kv_set("paused", "1")
    assert R.run(rctx)["looked"] == 0
    rctx.db.kv_set("paused", None)
    monkeypatch.setattr(R, "_cfg", lambda c, k, d: False if k == "on" else d)
    assert R.run(rctx)["looked"] == 0 and web.calls == []


def test_read_only_report(rctx, monkeypatch):
    firm(rctx, "Rep Lettings")
    Web(monkeypatch, {"https://replettings.co.uk/contact": (200, PLAIN)})
    assert "no runs yet" in R.report(RODB(rctx.settings.db_path))
    R.run(rctx)
    text = R.report(RODB(rctx.settings.db_path))
    assert "plain form now 1" in text and "found 1" in text


# ---------------------------------------------------------------- supply autopilot
def test_supply_pulls_both_sources_when_short(rctx, monkeypatch):
    calls = []
    monkeypatch.setattr(C, "on", lambda c: True)            # FIND1 16 Dec: the CT feed is OFF live; here switched on
    monkeypatch.setattr(R, "run", lambda c, limit=None, budget_s=0: calls.append(("rewatch", limit)) or
                        {"looked": 4, "requeued": 1})
    monkeypatch.setattr(C, "run", lambda c, fetch_now=True, add=None: calls.append(("ctlog", fetch_now, add)) or
                        {"added": 9, "fetched": fetch_now, "keyword": "lettings"})
    done = S.extra_sources(rctx, 1)
    assert done == {"rewatch_looked": 4, "rewatch_requeued": 1, "ctlog_added": 9}
    assert calls == [("rewatch", S.REWATCH_PER_RUN), ("ctlog", False, S.CTLOG_ADD_PER_LEVEL)]
    calls.clear()
    done = S.extra_sources(rctx, 2)                          # well behind: CT read early; re-watch once an hour
    assert calls == [("ctlog", True, 2 * S.CTLOG_ADD_PER_LEVEL)] and done["ctlog_read"] == "lettings"
    calls.clear()
    S.extra_sources(rctx, 2)
    assert calls == [("ctlog", False, 2 * S.CTLOG_ADD_PER_LEVEL)]        # CT early read at most every 2 h
    words = S.fixes_text({"rewatch_looked": 4, "rewatch_requeued": 1, "ctlog_added": 9})
    assert "4 set-aside CAPTCHA / no-form firms looked at again" in words and "9 new websites" in words


def test_supply_errors_never_stop_the_autopilot(rctx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(R, "run", boom)
    monkeypatch.setattr(C, "run", boom)
    monkeypatch.setattr(C, "on", lambda c: True)            # FIND1 16 Dec: the CT feed is OFF live; here switched on
    assert S.extra_sources(rctx, 2) == {"rewatch_error": "RuntimeError", "ctlog_error": "RuntimeError"}


def test_supply_fix_calls_extra_sources_only_when_short_of_firms(rctx, monkeypatch):
    seen = []
    monkeypatch.setattr(S, "extra_sources", lambda c, level: seen.append(level) or {"ctlog_added": 3})
    m = {"send_yield": 0.6, "form_rate": 0.2}
    done = S.fix(rctx, m, {"level": 2, "verdict": "short of firms", "shortfall": 100})
    assert seen == [2] and done["ctlog_added"] == 3
    S.fix(rctx, m, {"level": 2, "verdict": "checker behind", "shortfall": 100})
    S.fix(rctx, m, {"level": 0, "verdict": "on track", "shortfall": 0})
    assert seen == [2]                                      # checker behind / on track: nothing added to its queue


def test_supply_report_names_both_sources(rctx, monkeypatch):
    monkeypatch.setattr(C, "on", lambda c: True)            # FIND1 16 Dec: the CT feed is OFF live; here switched on
    lines = S.extra_sources_preview(rctx, 2)
    assert any("set-aside CAPTCHA / no-form firms" in x for x in lines)
    assert any("certificate logs" in x and "read the next keyword early" in x for x in lines)
