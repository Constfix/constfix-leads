"""BUG1 (coordinator 16 Dec): the daily cap counts ACCEPTED forms, so the last days' STORED proof levels are judged
again with today's rules on their stored evidence (forms/proof_rejudge.py). Live cases:
  #432 ecolionhousing  page   'Success!'  net 'the site's server refused it (HTTP 405)'   -> not sure
  #403 leawayservices  server (no words)  net 'form service: accepted (HTTP 200)', form posts to formsubmit.co -> not sure
  #482 seekerestates   server 'Thank you — we'll be in touch...' 'form service: accepted'  -> stays accepted"""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from leadbot.forms import proof_rejudge as PR
from leadbot.forms.submit import accepted_today
from leadbot.proof_words import caption

FS_NOTES = json.dumps({"signals": {"tool": "custom", "action_host": "formsubmit.co"}})


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _add(ctx, domain, level, text, net, notes=None, sent_at=None, status="sent"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, form_notes) VALUES (?,?,?,?,?,?)",
                        (domain.split(".")[0].upper() + " LTD", domain, f"https://{domain}/", "test", "contacted", notes))
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level, proof_text, "
                         "proof_net) VALUES (?,?,?,?,?,?,?,?,?)",
                         (fid, "form", "first", "x", status, sent_at or _now(), level, text, net))


@pytest.fixture
def rows(ctx):
    old = (datetime.now(timezone.utc) - timedelta(days=1, hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "refused": _add(ctx, "ecolionhousing.co.uk", "page", "Success!", "the site's server refused it (HTTP 405)"),
        "formsubmit": _add(ctx, "leawayservices.com", "server", None, "form service: accepted (HTTP 200)", FS_NOTES,
                           sent_at=old),
        "service_ok": _add(ctx, "seekerestates.com", "server", "Thank you — we'll be in touch within one working day.",
                           "form service: accepted (HTTP 200)"),
        "formspree": _add(ctx, "ironcladfire.co.uk", "server", "Thanks!",
                          "Formspree: accepted (HTTP 302); Formspree: accepted (HTTP 200)"),
        "mixed": _add(ctx, "pcm.co.com", "page", "Thank you", "the page took the form (HTTP 200); the site's server "
                                                                "refused it (HTTP 404)"),
        "no_net": _add(ctx, "lexbi.co.uk", "page", "Thank You!", None),
        "carrier": _add(ctx, "kareestates.co.uk", "page", "Your request has been sent",
                        "carrier: their site (HTTP 200); the page took the form (HTTP 200)"),
        "cf7": _add(ctx, "avanton.co.uk", "server", "Thank you for your message.", "Contact Form 7: mail_sent"),
    }


def _lvl(ctx, mid):
    before = "proof_level_before" if PR.has_column(ctx.db) else "NULL AS proof_level_before"
    return ctx.db.one(f"SELECT proof_level, {before}, proof_net FROM messages WHERE id=?", (mid,))


def test_only_what_the_stored_evidence_shows_is_re_judged(ctx, rows):
    p = PR.plan(ctx.db, 7, datetime.now(timezone.utc))
    got = {c["id"]: (c["from"], c["to"], c["rule"]) for c in p["changes"]}
    assert got == {rows["refused"]: ("page", "unconfirmed", "refused_thanks"),
                   rows["formsubmit"]: ("server", "unconfirmed", "formsubmit")}, got
    assert p["today_accepted_less"] == 1                                    # #432-like sent today, #403-like yesterday
    assert p["moves"] == {"page -> unconfirmed": 1, "server -> unconfirmed": 1}


def test_switched_off_by_default(ctx, rows):
    assert PR.settings(ctx) == {"on": False, "days": 7}
    assert PR.apply(ctx) is None and _lvl(ctx, rows["refused"])["proof_level"] == "page"


def test_apply_keeps_the_old_level_lowers_todays_accepted_count_and_is_idempotent(ctx, rows):
    before = accepted_today(ctx)
    res = PR.apply(ctx, days=7)
    assert res["changed"] == 2 and res["today_accepted_less"] == 1
    assert accepted_today(ctx) == before - 1
    r = _lvl(ctx, rows["refused"])
    assert (r["proof_level"], r["proof_level_before"]) == ("unconfirmed", "page")
    assert r["proof_net"].startswith("rejudged: their server only refused it (the site's server refused it (HTTP 405))") and \
        r["proof_net"].endswith("the site's server refused it (HTTP 405)")                 # the old evidence kept
    assert _lvl(ctx, rows["service_ok"])["proof_level"] == "server" and _lvl(ctx, rows["cf7"])["proof_level"] == "server"
    ev = [json.loads(x["data"]) for x in ctx.db.all("SELECT data FROM events WHERE type='proof_rejudged'")]
    assert sorted(e["rule"] for e in ev) == ["formsubmit", "refused_thanks"] and all(e["from"] for e in ev)
    assert PR.apply(ctx, days=7)["changed"] == 0                            # idempotent
    tone, line = caption("unconfirmed", "Success!", r["proof_net"])
    assert tone == "warn" and line == ("Site showed 'Success!', but their server only refused it (the site's server "
                                       "refused it (HTTP 405)) - not sure it arrived")


def test_undo_puts_every_level_back(ctx, rows):
    PR.apply(ctx, days=7)
    assert PR.undo(ctx) == {"found": 2, "restored": 0}                      # dry run first
    assert PR.undo(ctx, apply_it=True) == {"found": 2, "restored": 2}
    r = _lvl(ctx, rows["refused"])
    assert (r["proof_level"], r["proof_level_before"], r["proof_net"]) == \
        ("page", None, "the site's server refused it (HTTP 405)")


def test_the_job_applies_while_switched_on(ctx, rows, monkeypatch):
    monkeypatch.setattr(PR, "settings", lambda c: {"on": True, "days": 7})
    from leadbot.main import job_proof_rejudge
    job_proof_rejudge(ctx)
    assert _lvl(ctx, rows["formsubmit"])["proof_level"] == "unconfirmed"


def test_read_only_report(ctx, rows):
    ctx.db.insert("INSERT INTO events(type, source, data) VALUES ('form_failed', 'forms', ?)",
                  (json.dumps({"detail": "no confirmation and the form is unchanged",
                               "send_button": {"text": "Prepare email enquiry"}}),))
    out = PR.report(SimpleNamespace(db=ctx.db.path, days=7, examples=20))
    assert "would change" in out and "2 would change" in out and "drop by 1" in out
    assert "refused_thanks 1" in out and "formsubmit 1" in out
    assert "1 'page' proofs with no network record" in out and "1 email-app forms" in out
    assert f"#{rows['refused']}" in out and f"#{rows['formsubmit']}" in out
    assert _lvl(ctx, rows["refused"])["proof_level"] == "page"              # read-only
