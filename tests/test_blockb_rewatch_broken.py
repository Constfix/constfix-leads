"""BLOCKB task 13 (research R1 round 5, R6): verified firms parked on 'none' because their form is broken ON THEIR
SIDE (their form mail broken, HTTP 5xx / 404 / 410) get ONE re-look 30+ days later; a plain form now -> back on the
form route (never email). Refusals (403 / firewall / bot check / CAPTCHA) never."""
import json

from leadbot.finder import rewatch as R
from leadbot.forms.prefilter import FILTER
from tests.test_rewatch import CAPTCHA, PLAIN, Web, firm, rctx  # noqa: F401  fixtures


def broken(ctx, name, problem, days=35):
    fid = firm(ctx, name, status="verified", reason=None, channel="none", days=days,
               notes={"has_form": True, "usable": False, "form_problem": problem},
               form_url=f"https://{name.lower().replace(' ', '')}.co.uk/contact")
    ctx.db.execute("INSERT INTO events(ts, type, firm_id, source, data) VALUES (datetime('now', ?), 'form_rerouted', "
                   "?, 'forms', ?)", (f"-{days} days", fid, json.dumps({"why": problem, "to": "none"})))
    return fid


def test_a_broken_form_gets_one_relook_after_30_days(rctx, monkeypatch):
    mail = broken(rctx, "Mail Lettings", "their own form mail is broken (CF7 mail_failed)")
    e500 = broken(rctx, "Five Lettings", "their form posts to a server error (HTTP 500)")
    still = broken(rctx, "Still Lettings", "their form posts to a page that doesn't exist (HTTP 404)")
    fresh = broken(rctx, "Fresh Lettings", "their own form mail is broken", days=10)              # not yet
    wall = broken(rctx, "Wall Lettings", "their site's firewall turned the bot away (HTTP 403)")  # never
    rctx.db.kv_set(f"{FILTER}{mail}", json.dumps({"kind": "broken", "why": "mail_failed", "until": "2027-02-01"}))
    Web(monkeypatch, {"https://maillettings.co.uk/contact": (200, PLAIN),
                      "https://fivelettings.co.uk/contact": (200, PLAIN),
                      "https://stilllettings.co.uk/contact": (200, CAPTCHA)})
    assert {r["id"] for r in R.broken_candidates(rctx, 50)} == {mail, e500, still}            # old code: none
    out = R.run(rctx)
    assert out["broken_looked"] == 3 and out["broken_reopened"] == 2
    ch = {r["id"]: r["channel"] for r in rctx.db.all("SELECT id, channel FROM firms")}
    assert ch[mail] == ch[e500] == "form" and ch[still] == ch[fresh] == ch[wall] == "none"
    assert "email" not in ch.values()                                                      # never emailed
    n = json.loads(rctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (mail,)))
    assert "form_problem" not in n and n["form_problem_before"].startswith("their own form mail") and n["usable"]
    assert json.loads(rctx.db.kv_get(f"{FILTER}{mail}"))["until"] < "2026-12-16"         # their 'broken' filter is over
    rctx.db.execute("UPDATE firms SET channel='none', form_notes=? WHERE id=?",
                    (json.dumps({"form_problem": "their own form mail is broken"}), mail))   # broken again
    assert R.broken_candidates(rctx, 50) == []                                                 # once ever
