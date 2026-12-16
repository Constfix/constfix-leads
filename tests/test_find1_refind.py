"""FIND1 16 Dec: one more look at verified firms the forms lane parked on 'none' for 'no contact form found'
(leadbot/forms/refind.py). Live (diag 20261216-fnd1-a/c): 214 on 'none'; ~31 'no form' / site too slow; the rest
CAPTCHA, refused, broken, wrong-purpose or email-program forms - those stay skipped (Ray's rules)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.forms import refind as R
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures


def firm(ctx, domain, skip=None, notes=None, channel="none", status="verified", website=None, score=1.0):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_notes, is_corporate) "
        "VALUES (?,?,?,?,?,?,?,?,1)", (f"{domain.split('.')[0].title()} Ltd", domain, website or f"https://{domain}/",
                                       "test", status, channel, score, json.dumps(notes) if notes else None))
    if skip:
        ctx.db.log_event("form_skipped", fid, "forms", {"reason": skip})
    return fid


FOUND = {"has_form": True, "usable": True, "form_url": "https://a.test/contact", "captcha": False, "form_kind": "general",
         "via_hint": True}


def _row(ctx, fid):
    return ctx.db.one(f"SELECT f.*, ({R.LAST_SKIP}) AS last_skip FROM firms f WHERE f.id=?", (fid,))


def test_groups_follow_rays_rules(ctx):
    cases = {
        "no general enquiry form found": "no_form",
        "time limit hit (site hung) (second time)": "no_form",
        "site not loading (TimeoutError) (second time)": "no_form",
        "site too slow to look through in time (2 page(s) read) (second time)": "no_form",
        "captcha form (we only use forms without a CAPTCHA)": "captcha",
        "their site's firewall turned the bot away": "refused",
        "gave up: form failed twice (no confirmation and the form is unchanged)": "broken",
        "this form only opens an email program; nothing goes to their server": "mailto",
        "resident_repair_form": "wrong_form",
        "a booking form (it asks 'Message')": "wrong_form",
        "no box for our message on this form": "broken",
        "send_gate: x.co.uk found in sales@ Gmail (1 sent, 0 received)": "other",
    }
    for i, (skip, want) in enumerate(cases.items()):
        assert R.group(_row(ctx, firm(ctx, f"g{i}.test", skip))) == want, skip
    # the notes win: a 'no form' skip on a firm whose notes say CAPTCHA / refused is never looked at again
    assert R.group(_row(ctx, firm(ctx, "n1.test", "no general enquiry form found", {"captcha": True}))) == "captcha"
    assert R.group(_row(ctx, firm(ctx, "n2.test", "no general enquiry form found", {"browser_blocked": True}))) \
        == "refused"
    assert R.group(_row(ctx, firm(ctx, "n3.test", None, None))) == "other"


def test_one_look_per_firm_puts_a_usable_form_back_on_the_form_route(ctx):
    a = firm(ctx, "a.test", "no general enquiry form found", score=2.0)
    b = firm(ctx, "b.test", "time limit hit (site hung) (second time)")
    c = firm(ctx, "c.test", "captcha form (we only use forms without a CAPTCHA)")
    d = firm(ctx, "d.test", "their site's firewall turned the bot away")
    e = firm(ctx, "e.test", "no general enquiry form found", status="contacted")
    ctx.db.execute("INSERT INTO suppression(kind, value, reason, source) VALUES ('domain','s.test','dnc','test')")
    s = firm(ctx, "s.test", "no general enquiry form found")
    looked = []

    def inspect(c_, fid):
        looked.append(fid)
        return dict(FOUND) if fid == a else {"has_form": False, "reason": "no general enquiry form found",
                                             "pages": ["https://b.test/"], "seen": [{"u": "/", "forms": 0}]}
    out = R.run(ctx, inspect=inspect)
    assert looked == [a, b] and out["looked"] == 2 and out["found"] == 1 and out["none"] == 1
    fa = ctx.db.one("SELECT * FROM firms WHERE id=?", (a,))
    assert fa["channel"] == "form" and fa["form_url"] == "https://a.test/contact" and fa["status"] == "verified"
    assert ctx.db.one("SELECT channel FROM firms WHERE id=?", (b,))["channel"] == "none"
    for fid in (c, d, e, s):
        assert fid not in looked
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='form_refound' AND firm_id=?", (a,))["data"])
    assert ev["via_hint"] is True and ev["was"] == "no general enquiry form found"
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='form_refind' AND firm_id=?", (b,))["data"])
    assert ev["outcome"] == "none" and ev["seen"] == [{"u": "/", "forms": 0}]
    looked.clear()
    assert R.run(ctx, inspect=inspect)["looked"] == 0 and looked == []          # once per firm, ever


def test_wrong_purpose_or_captcha_forms_found_on_the_look_stay_parked(ctx):
    found = {
        "w.test": {**FOUND, "wrong_form": "valuation / viewing / payment / newsletter form"},
        "k.test": {**FOUND, "captcha": True, "usable": False},
        "t.test": {**FOUND, "tenant_form": True},
        "bk.test": {**FOUND, "booking_form": "a booking form", "usable": False},
        "u.test": {**FOUND, "usable": False, "unfillable_required": ["Bedrooms *"]},
        "sl.test": {"has_form": False, "transient": True, "reason": "site too slow to look through in time"},
    }
    ids = {d: firm(ctx, d, "no general enquiry form found") for d in found}
    by_id = {v: found[k] for k, v in ids.items()}
    out = R.run(ctx, limit=20, inspect=lambda c, fid: dict(by_id[fid]))
    assert out["found"] == 0 and out["looked"] == 6 and out["down"] == 1
    assert {r["channel"] for r in ctx.db.all("SELECT channel FROM firms")} == {"none"}


def test_daily_cap_and_switch(ctx, monkeypatch):
    for i in range(5):
        firm(ctx, f"cap{i}.test", "no general enquiry form found")
    monkeypatch.setattr(R, "_cfg", lambda c: {"enabled": True, "per_day": 3, "per_run": 2})
    stub = lambda c, fid: {"has_form": False, "reason": "no general enquiry form found"}  # noqa: E731
    assert R.run(ctx, inspect=stub)["looked"] == 2
    assert R.run(ctx, inspect=stub)["looked"] == 1                              # 3 a day
    assert R.run(ctx, inspect=stub)["looked"] == 0
    monkeypatch.setattr(R, "_cfg", lambda c: {"enabled": False})
    ctx.now = lambda: __import__("datetime").datetime(2030, 1, 1, tzinfo=__import__("datetime").timezone.utc)
    assert R.run(ctx, inspect=stub)["looked"] == 0
    assert R.on(ctx) is False


def test_live_config_and_job():
    import yaml
    lim = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "limits.yaml").read_text())
    assert lim["forms"]["refind"] == {"enabled": True, "per_day": 40, "per_run": 8, "email_per_day": 80,
                                      "email_per_run": 6}             # BLOCKB task 12: + the email-lane look
    src = (Path(__file__).resolve().parents[1] / "leadbot" / "main.py").read_text()
    assert 'Job("refind", job_refind, every=timedelta(minutes=30), lane="check")' in src


def test_report_is_read_only(ctx):
    a = firm(ctx, "a.test", "no general enquiry form found")
    firm(ctx, "c.test", "captcha form (we only use forms without a CAPTCHA)")
    firm(ctx, "b.test", "gave up: form failed twice (x)")
    text = R.report(RODB(ctx.settings.db_path))
    assert "Verified on 'none' now: 3 - no_form 1 · captcha 1 · broken 1" in text
    assert "Looked at so far: 0 · usable form found 0 · still to look at 1" in text
    R.run(ctx, inspect=lambda c, fid: dict(FOUND))
    text = R.report(RODB(ctx.settings.db_path))
    assert "usable form found 1 · still to look at 0" in text and "Found ones now: verified/form 1" in text
    assert ctx.db.one("SELECT channel FROM firms WHERE id=?", (a,))["channel"] == "form"


def test_diagnostics_allowlist():
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_refind", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_refind"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot forms.refind --report")] == [["forms.refind", "--report"]]
    for bad in ("leadbot forms.refind --apply", "leadbot forms.refind run", "leadbot forms.refind --db /x"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_real_finder_finds_the_form_the_lane_missed(fctx, site, browser):  # noqa: F811
    """End to end with the real browser: the lane started on the home page (no link it could follow) and parked the
    firm; the last crawl had read the contact page, where the form is drawn by JavaScript."""
    fid = firm(fctx, "northgate.test", "no general enquiry form found", website=f"{site}/find1_home.html")
    fctx.db.log_event("verified", fid, "checker", {"pages": [f"{site}/find1_home.html", f"{site}/find1_contact.html"],
                                                   "channel": "form"})
    from leadbot.forms.inspect import inspect_form            # the bot: its own browser per look (check lane)
    out = R.run(fctx, inspect=lambda c, f: inspect_form(c, f, browser=browser))
    assert out["found"] == 1, out
    f = fctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert f["channel"] == "form" and f["form_url"].endswith("/find1_contact.html")
    assert not Handler.posts                                         # nothing typed, ticked or pressed
