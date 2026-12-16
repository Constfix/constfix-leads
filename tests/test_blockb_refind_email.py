"""BLOCKB task 12 (research R1 round 5, R1 / R2): 261 verified email-lane firms had no form URL found at check time
(form notes empty), 34 more a form page with no usable form. The same ONE browser look forms.refind gives 'no form'
firms (22% found a usable form): a usable general enquiry form -> channel 'form' (Ray: 'form whenever there's a
usable form without a CAPTCHA'). Never Ray's big managers / Fixflo users (email by his rule), never a CAPTCHA /
refused / broken / wrong-purpose / mailto firm; at most 80 a day."""
import json

import pytest

from leadbot.forms import refind as R
from tests.test_find1_refind import FOUND, firm


def _inspect(found_for):
    def inspect(ctx, fid):
        d = ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (fid,))
        return {**FOUND, "form_url": f"https://{d}/contact"} if d in found_for else {"has_form": False}
    return inspect


@pytest.mark.email_live                       # Ray's live email settings: big managers / Fixflo users stay on email
def test_email_lane_firms_with_no_form_found_get_one_look(ctx):
    nonotes = firm(ctx, "plain.test", channel="email", score=2.0)
    noform = firm(ctx, "noform.test", channel="email", notes={"has_form": False, "pages": ["/contact"]})
    captcha = firm(ctx, "captcha.test", channel="email", notes={"has_form": False, "captcha": True})
    hasform = firm(ctx, "hasform.test", channel="email", notes={"has_form": True, "form_url": "https://x/c"})
    big = firm(ctx, "big.test", channel="email")
    ctx.db.execute("UPDATE firms SET big_blocks=40 WHERE id=?", (big,))
    portal = firm(ctx, "portal.test", channel="email")
    ctx.db.execute("INSERT INTO firm_portals(firm_id, portal, url, how) VALUES (?,?,?,?)",
                   (portal, "fixflo", "https://portal.fixflo.com/", "site"))
    contacted = firm(ctx, "sent.test", channel="email", status="contacted")
    got = {r["id"] for r in R.email_candidates(ctx, 50)}
    assert got == {nonotes, noform}                                    # old code: no such sweep
    out = R.run(ctx, inspect=_inspect({"plain.test"}))
    assert out["email_looked"] == 2 and out["email_found"] == 1
    ch = {r["id"]: r["channel"] for r in ctx.db.all("SELECT id, channel FROM firms")}
    assert ch[nonotes] == "form" and ch[noform] == "email"             # no form: stays on email
    assert all(ch[i] == "email" for i in (captcha, hasform, big, portal, contacted))
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type=? AND firm_id=?", (R.EVENT_FOUND, nonotes)))
    assert ev["from"] == "email"
    assert R.email_candidates(ctx, 50) == []                           # once per firm


def test_email_cap_and_the_none_group_keep_their_own_caps(ctx, monkeypatch):
    for i in range(5):
        firm(ctx, f"e{i}.test", channel="email")
    firm(ctx, "n.test", "no general enquiry form found")
    monkeypatch.setattr(R, "_cfg", lambda c: {"enabled": True, "per_day": 40, "per_run": 8, "email_per_day": 3,
                                               "email_per_run": 10})
    out = R.run(ctx, inspect=_inspect(set()))
    assert out["looked"] == 1 and out["email_looked"] == 3
    assert R.run(ctx, inspect=_inspect(set())).get("email_looked") is None      # the day's 3 used


def test_report_counts_the_email_group(ctx):
    firm(ctx, "plain.test", channel="email")
    from leadbot.audit import RODB
    text = R.report(RODB(ctx.settings.db_path))
    assert "Email lane, no form found at check time (BLOCKB): still to look at 1" in text
