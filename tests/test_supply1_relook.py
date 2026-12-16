"""SUPPLY1 16 Dec: verified email-lane firms judged before the form-finder fixes are looked at ONCE more with today's
finder (forms/relook.py). A real general enquiry form with no CAPTCHA -> forms lane (form-ready for the lane's own
picker); everything else stays. Local fixtures only (tests/fixtures/forms), no network."""
import importlib.util
import json
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

from leadbot.context import UK
from leadbot.forms import relook as R
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures

BEFORE = "2026-12-16 01:30:00"          # judged by the old finder
NOON = datetime(2026, 12, 16, 12, 0, tzinfo=UK)


def _email_firm(ctx, key, website, *, form_url=None, notes=None, checked=BEFORE, score=1.0, status="verified",
                channel="email"):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, form_notes, is_corporate, "
        "checked_at) VALUES (?,?,?,?,?,?,?,?,?,1,?)",
        (f"{key.title()} Ltd", f"{key}.test", website, "test", status, channel, score, form_url,
         json.dumps(notes) if notes is not None else None, checked))
    ctx.db.execute("INSERT INTO contacts(firm_id, email, source_url, source_kind, is_generic, published_on_own_site) "
                   "VALUES (?,?,?,?,1,1)", (fid, f"info@{key}.test", website, "own_site"))
    return fid


@pytest.fixture
def rctx(ctx):
    ctx.now = lambda: NOON
    return ctx


class _Sess:
    """Stands in for browser.Session: the module's shared test browser, never killed."""
    def __init__(self, b):
        self.b = b

    def get(self):
        return self.b

    def kill(self):
        pass


def _factory(b):
    @contextmanager
    def make():
        yield _Sess(b)
    return make


def _fake_look(monkeypatch, answers: dict):
    """look() answers by firm key without a browser."""
    def look(ctx, sess, firm, deadline):
        return answers[firm["domain"].split(".")[0]]
    monkeypatch.setattr(R, "look", look)

    @contextmanager
    def make():
        yield None
    return make


FORM = {"has_form": True, "usable": True, "form_url": "https://acme.test/connect", "captcha": False, "fields": [],
        "pages": ["https://acme.test/", "https://acme.test/connect"]}


# ------------------------------------------------------------------ what moves and what doesn't
@pytest.mark.parametrize("notes,verdict", [
    (FORM, "form"),
    ({**FORM, "widget": True}, "form"),
    ({**FORM, "captcha": True, "usable": False}, "captcha"),
    ({**FORM, "booking_form": "valuation booking", "usable": False}, "wrong_form"),
    ({**FORM, "wrong_form": "careers form"}, "wrong_form"),
    ({**FORM, "tenant_form": True}, "wrong_form"),
    ({**FORM, "resident_repair_form": True, "usable": False}, "wrong_form"),
    ({**FORM, "mailto_form": True}, "mailto"),
    ({**FORM, "signup_form": True}, "signup"),
    ({**FORM, "no_solicitation": True, "usable": False}, "no_sales"),
    ({**FORM, "unfillable_required": ["file upload"], "usable": False}, "unfillable"),
    ({"has_form": False, "reason": "no general enquiry form found"}, "none"),
    ({"has_form": False, "no_message_form": True}, "details_only"),
    ({"has_form": False, "blocked": True, "reason": "robots.txt disallows"}, "refused"),
    ({"has_form": False, "blocked": True, "reason": "blocked (HTTP 403)"}, "refused"),
    ({"has_form": False, "transient": True, "reason": "site not loading"}, "down"),
])
def test_only_a_real_general_enquiry_form_moves(rctx, notes, verdict):
    fid = _email_firm(rctx, "acme", "https://acme.test/")
    f = rctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    got, merged = R.judge(rctx, f, notes)
    assert got == verdict
    assert (merged is not None) == (verdict == "form")
    if merged:
        assert merged["usable"] and not merged["captcha"] and merged["form_kind"] == "general"


def test_learned_human_check_keeps_the_firm_in_email(rctx, monkeypatch):
    from leadbot.forms import prefilter
    monkeypatch.setattr(prefilter, "at_check", lambda c, fid, n: {**n, "human_check": ["turnstile"], "captcha": True})
    fid = _email_firm(rctx, "acme", "https://acme.test/")
    assert R.judge(rctx, rctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)), FORM)[0] == "captcha"


@pytest.mark.email_live                    # live thresholds: 20+ blocks / Fixflo users go to email
def test_who_is_looked_at(rctx):
    db = rctx.db
    noform = _email_firm(rctx, "noform", "https://noform.test/", score=0.5)
    noform2 = _email_firm(rctx, "noform2", "https://noform2.test/", score=2.0)
    careers = _email_firm(rctx, "careers", "https://careers.test/", form_url="https://careers.test/jobs",
                          notes={"has_form": True, "careers": True, "usable": False}, score=9.0)
    captcha = _email_firm(rctx, "captcha", "https://captcha.test/", form_url="https://captcha.test/contact",
                          notes={"has_form": True, "captcha": True, "usable": False})
    after = _email_firm(rctx, "after", "https://after.test/", checked="2026-12-16 04:00:00")
    formlane = _email_firm(rctx, "formlane", "https://formlane.test/", channel="form")
    contacted = _email_firm(rctx, "contacted", "https://contacted.test/", status="contacted")
    msg = _email_firm(rctx, "msg", "https://msg.test/")
    db.execute("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?, 'email', 'first', 'x', 'queued')",
               (msg,))
    hist = _email_firm(rctx, "hist", "https://hist.test/")
    db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
               "('hist.test', 'Hist', 'form', '2026-12-09', 'forms_used:sent')")
    worked = _email_firm(rctx, "worked", "https://worked.test/")              # Ray's 'worked, not sent' row: no block
    db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
               "('worked.test', 'Worked', 'form', '2026-12-09', 'forms_used:worked_not_sent')")
    big = _email_firm(rctx, "big", "https://big.test/")
    db.execute("UPDATE firms SET big_blocks=40 WHERE id=?", (big,))
    supp = _email_firm(rctx, "supp", "https://supp.test/")
    db.suppress("domain", "supp.test", "test", "test")
    plat = _email_firm(rctx, "plat", "https://plat.test/", form_url="https://plat.test/valuation",
                       notes={"has_form": True, "platform_widget": True, "form_kind": "valuation"})
    got = [f["id"] for f in R.candidates(rctx)]
    # no form found first (best score first), then the wrong-purpose form; CAPTCHA forms never
    assert got == [noform2, worked, noform, careers]
    for out in (captcha, after, formlane, contacted, msg, hist, big, supp, plat):
        assert out not in got
    db.kv_set(R.KEY + str(noform2), "none 2026-12-16")
    assert [f["id"] for f in R.candidates(rctx, 2)] == [worked, noform]


def test_run_moves_marks_once_and_keeps_the_daily_cap(rctx, monkeypatch):
    db = rctx.db
    acme = _email_firm(rctx, "acme", "https://acme.test/", score=3.0)
    none = _email_firm(rctx, "none", "https://none.test/", score=2.0)
    down = _email_firm(rctx, "down", "https://down.test/", score=1.0,
                       form_url="https://down.test/careers", notes={"has_form": True, "careers": True})
    make = _fake_look(monkeypatch, {"acme": FORM, "none": {"has_form": False},
                                    "down": {"has_form": False, "transient": True, "reason": "HTTP 503"}})
    res = R.run(rctx, session_factory=make)
    assert res["looked"] == 3 and res["moved"] == 1
    f = db.one("SELECT * FROM firms WHERE id=?", (acme,))
    assert (f["channel"], f["status"], f["form_url"]) == ("form", "verified", "https://acme.test/connect")
    assert json.loads(f["form_notes"])["relook"] == R.VERSION
    ev = json.loads(db.scalar("SELECT data FROM events WHERE type=? AND firm_id=?", (R.EVENT, acme)))
    assert ev["from"] == "email" and ev["was_form_url"] is None and ev["form_url"] == "https://acme.test/connect"
    assert db.one("SELECT 1 FROM contacts WHERE firm_id=?", (acme,))               # nothing deleted
    assert db.scalar("SELECT channel FROM firms WHERE id=?", (none,)) == "email"
    assert db.kv_get(R.KEY + str(none)).startswith("none ")
    assert db.kv_get(R.KEY + str(down)) is None and db.kv_get(R.TRY_KEY + str(down)) == "2026-12-16"
    # the forms lane's own picker now has it: form-ready
    from leadbot.forms.submit import pick_firms
    assert acme in [r["id"] for r in pick_firms(rctx, 50)]
    # once per firm; the site that didn't load waits for a later day
    assert R.run(rctx, session_factory=make) == {}
    rctx.now = lambda: datetime(2026, 12, 17, 12, 0, tzinfo=UK)
    res2 = R.run(rctx, session_factory=make)
    assert res2["looked"] == 1 and db.kv_get(R.KEY + str(down)).startswith("down ")
    # daily cap
    for i in range(5):
        _email_firm(rctx, f"cap{i}", f"https://cap{i}.test/")
    monkeypatch.setattr(R, "DEFAULTS", {**R.DEFAULTS, "per_day": 3})
    _fake_look(monkeypatch, {f"cap{i}": {"has_form": False} for i in range(5)})
    assert R.run(rctx, session_factory=make)["looked"] == 2              # 1 already today + 2 = the cap of 3
    assert R.run(rctx, session_factory=make) == {} and not R.due(rctx)


def test_a_firm_that_changed_meanwhile_is_left_alone(rctx, monkeypatch):
    acme = _email_firm(rctx, "acme", "https://acme.test/")

    def look(ctx, sess, firm, deadline):                  # the email lane sends to it while we look
        ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?, 'email', 'first', 'x', "
                       "'sent')", (firm["id"],))
        return FORM
    monkeypatch.setattr(R, "look", look)

    @contextmanager
    def make():
        yield None
    res = R.run(rctx, session_factory=make)
    assert res["moved"] == 0 and res["verdicts"] == {"skipped": 1}
    assert rctx.db.scalar("SELECT channel FROM firms WHERE id=?", (acme,)) == "email"


def test_switch_off_and_checker_busy(rctx, monkeypatch):
    _email_firm(rctx, "acme", "https://acme.test/")
    assert R.due(rctx)
    for i in range(25):
        rctx.db.execute("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)",
                        (f"W{i}", f"w{i}.test", "test", "found"))
    assert not R.due(rctx)                                 # the checker has more than 20 waiting: its turn
    rctx.db.execute("UPDATE firms SET status='rejected' WHERE status='found'")
    assert R.due(rctx)
    monkeypatch.setattr(rctx.tunables, "get", lambda *k, default=None: {"enabled": False}
                        if k == ("forms", "email_relook") else default)
    assert not R.due(rctx) and R.run(rctx) == {}


def test_undo_puts_back_what_the_firm_had(rctx, monkeypatch):
    old = {"has_form": True, "careers": True, "usable": False}
    acme = _email_firm(rctx, "acme", "https://acme.test/", form_url="https://acme.test/jobs", notes=old)
    sent = _email_firm(rctx, "sent", "https://sent.test/")
    make = _fake_look(monkeypatch, {"acme": FORM, "sent": {**FORM, "form_url": "https://sent.test/contact"}})
    assert R.run(rctx, session_factory=make)["moved"] == 2
    rctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at) VALUES "
                    "(?, 'form', 'first', 'x', 'sent', datetime('now', '+1 minute'))", (sent,))
    assert R.undo(rctx) == {"found": 2, "restored": 0, "kept_contacted": 1}
    assert R.undo(rctx, apply=True)["restored"] == 1
    f = rctx.db.one("SELECT * FROM firms WHERE id=?", (acme,))
    assert (f["channel"], f["form_url"], json.loads(f["form_notes"])) == ("email", "https://acme.test/jobs", old)
    assert rctx.db.scalar("SELECT channel FROM firms WHERE id=?", (sent,)) == "form"


def test_report_counts(rctx, monkeypatch):
    _email_firm(rctx, "acme", "https://acme.test/")
    _email_firm(rctx, "none", "https://none.test/")
    _email_firm(rctx, "captcha", "https://captcha.test/", form_url="https://captcha.test/c",
                notes={"has_form": True, "captcha": True})
    make = _fake_look(monkeypatch, {"acme": FORM, "none": {"has_form": False}})
    R.run(rctx, session_factory=make)
    text = R.report(rctx)
    assert "Moved to the forms lane: 1" in text and "CAPTCHA forms 1" in text and "Looked at so far: 2" in text
    assert "general enquiry form, no CAPTCHA -> forms lane 1" in text and "still no contact form 1" in text


def test_forms_lane_no_form_set_asides_are_looked_at_too(rctx, monkeypatch):
    """Firms the forms lane set aside (channel 'none') because the OLD finder saw no form at send time: same pool.
    Never a firewall / broken-mail / given-up one, never one skipped by the new finder, never one with a form gone."""
    db = rctx.db

    def none_firm(key, skip_ts="2026-12-16 01:00:00", reason="no general enquiry form found", extra=None):
        fid = _email_firm(rctx, key, f"https://{key}.test/", channel="none")
        db.execute("INSERT INTO events(type, firm_id, source, data, ts) VALUES ('form_skipped', ?, 'forms', ?, ?)",
                   (fid, json.dumps({"reason": reason}), skip_ts))
        if extra:
            db.execute("INSERT INTO events(type, firm_id, source, data) VALUES (?, ?, 'forms', '{}')", (extra, fid))
        return fid
    old = none_firm("old")
    blocked_msg = none_firm("blockedmsg")
    db.execute("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?, 'form', 'first', 'x', 'blocked')",
               (blocked_msg,))
    new = none_firm("new", skip_ts="2026-12-16 05:00:00")                   # the current finder said so
    firewall = none_firm("firewall", extra="form_rerouted")
    other = none_firm("other", reason="their form has a CAPTCHA")
    sent = none_firm("sent")
    db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
               "(?, 'form', 'first', 'x', 'failed', '2026-12-15 10:00:00')", (sent,))
    got = {f["id"] for f in R.candidates(rctx)}
    assert got == {old, blocked_msg}, (got, new, firewall, other, sent)
    make = _fake_look(monkeypatch, {"old": FORM, "blockedmsg": {"has_form": False}})
    assert R.run(rctx, session_factory=make)["moved"] == 1
    f = db.one("SELECT * FROM firms WHERE id=?", (old,))
    assert f["channel"] == "form" and f["form_url"] == FORM["form_url"]
    assert json.loads(db.scalar("SELECT data FROM events WHERE type=? AND firm_id=?", (R.EVENT, old)))["from"] == "none"
    assert db.scalar("SELECT channel FROM firms WHERE id=?", (blocked_msg,)) == "none"
    from leadbot.forms.submit import pick_firms
    assert old in [r["id"] for r in pick_firms(rctx, 50)]
    assert R.undo(rctx, apply=True)["restored"] == 1 and db.scalar("SELECT channel FROM firms WHERE id=?", (old,)) == "none"


# ------------------------------------------------------------------ the real finder, end to end
def test_lets_connect_contact_page_moves_an_email_firm_to_forms(fctx, site, browser):
    """Live 16 Dec shape: the old finder only followed 'contact / enquire' links; this firm's contact page is linked
    'Let's connect'. The real inspect_page (robots, its own pages) finds it now; the firm becomes form-ready."""
    fctx.now = lambda: NOON
    oak = _email_firm(fctx, "oak", f"{site}/home_connect.html")
    cap = _email_firm(fctx, "cap", f"{site}/recaptcha.html", score=0.5)            # a CAPTCHA form: never moved
    res = R.run(fctx, session_factory=_factory(browser))
    assert res["looked"] == 2 and res["moved"] == 1, res
    f = fctx.db.one("SELECT * FROM firms WHERE id=?", (oak,))
    assert f["channel"] == "form" and f["form_url"].endswith("/connect.html")
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (cap,)) == "email"
    assert fctx.db.kv_get(R.KEY + str(cap)).startswith("captcha ")
    assert not Handler.posts                                                       # nothing typed or sent


def test_sample_is_read_only(fctx, site, browser):
    fctx.now = lambda: NOON
    oak = _email_firm(fctx, "oak", f"{site}/home_connect.html")
    res = R.run(fctx, apply=False, limit=5, session_factory=_factory(browser))
    assert res["moved"] == 1 and res["rows"][0]["form_url"].endswith("/connect.html")
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (oak,)) == "email"
    assert fctx.db.kv_get(R.KEY + str(oak)) is None and not fctx.db.one(
        "SELECT 1 FROM events WHERE type IN (?, 'relook_run')", (R.EVENT,))


# ------------------------------------------------------------------ wiring
def test_job_runs_in_the_checker_lane_and_the_report_is_allowlisted():
    from leadbot.main import jobs
    j = next(x for x in jobs() if x.name == "email_relook")
    assert j.lane == "check" and j.when is not None
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot forms.relook --report\n")[0].args == ["forms.relook", "--report"]
    assert core.parse_request("leadbot forms.relook --sample 20\n")[0].args == ["forms.relook", "--sample", "20"]
    for bad in ("leadbot forms.relook --undo\n", "leadbot forms.relook --undo --apply\n",
                "leadbot forms.relook --sample 31\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
