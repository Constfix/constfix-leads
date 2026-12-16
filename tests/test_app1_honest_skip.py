"""APP1 (coordinator 16 Dec, delivery: forms that fail because of us).

Live (diag 20261216-app1-e/-f): of the board's 'required choices left unanswered' list, wfs 'Which sector', fern
Wix 'Survey Type', noorfire tiles and burstone 'region' are answered by master's code already (bug2@87424b1,
blockers@babcb08 - their own tests); perfectstay 'Max 120 characters' is a box too small for any honest version of our
message (the opt-out line alone is 88 characters) -> skipped, never pressed (bug2). What was still wrong:

1. keystagecic: every box of 'General / Praise / Suggestion / Interested in Joining / I am a Landlord' required and
   nothing clears the others. We tick 'General' (the one true answer); the browser still insists on the rest. That
   was reported as OUR failure (red, retried, given up). No honest answer exists, so: skipped quietly, like a form
   with no box for our message - never pressed, not a failure, not retried.
2. warrenputney (3383): their app drew the whole form again while we filled it; the next look-up of the form waited
   15 s and crashed the attempt (form_error). Now: seen at once, a clear reason, never pressed, the normal one-more-try.
"""
import json
import time

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from leadbot.forms import unblock as U
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    fctx.settings.allow_privacy_tickbox = True
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


def test_keystage_every_box_required_is_skipped_quietly_never_pressed(live, site, browser):
    fid = add_firm(live, site, "keystage.html", key="keystage")
    Handler.posts.clear()
    c = _run(live, browser)
    assert c["failed"] == 0 and c["sent"] == 0 and not Handler.posts                  # never pressed, not a failure
    m = _msg(live, fid)
    assert m["status"] == "blocked" and m["sent_at"] is None
    why = m["blocked_reason"]
    assert why.startswith("required fields we can't fill honestly: their form insists on ticking"), why
    assert "'Praise'" in why and "I am a Landlord" in why and "'General'" not in why
    quiet = [json.loads(r["data"]) for r in live.db.all("SELECT data FROM events WHERE type='form_skipped_quietly' "
                                                        "AND firm_id=?", (fid,))]
    assert quiet == [{"why": "no_honest_answer"}]
    ev = json.loads(live.db.scalar("SELECT data FROM events WHERE type='form_no_honest_answer' AND firm_id=?", (fid,)))
    assert "Praise" in ev["boxes"] and not any("General" in b for b in ev["boxes"])
    run = json.loads(live.db.scalar("SELECT data FROM events WHERE type='forms_run' ORDER BY id DESC LIMIT 1"))
    assert run["skipped_by"].get("no_honest_answer") == 1 and "no_honest_answer" not in (run.get("blocked_by") or {})
    f = live.db.one("SELECT channel FROM firms WHERE id=?", (fid,))
    assert f["channel"] == "none" and live.db.kv_get(f"form_retry:{fid}") == "0"           # not retried: won't change


def test_only_dishonest_ticks_make_it_a_skip_anything_else_stays_our_failure():
    st = {"field_info": {"1": {"label": "Praise"}, "2": {"label": "I am a Landlord with a property to let"},
                         "3": {"label": "General"}, "4": {"label": "I agree to the privacy policy"},
                         "5": {"label": "Your phone"}}}
    praise = {"i": 1, "type": "checkbox", "checked": False}
    landlord = {"i": 2, "type": "checkbox", "checked": False}
    assert U.no_honest_ticks([praise, landlord], st) == ["Praise", "I am a Landlord with a property to let"]
    assert U.no_honest_ticks([], st) == []
    assert U.no_honest_ticks([praise, {"i": 3, "type": "checkbox", "checked": False}], st) == []   # General: ours
    assert U.no_honest_ticks([praise, {"i": 4, "type": "checkbox", "checked": False}], st) == []   # consent: rules
    assert U.no_honest_ticks([praise, {"i": 5, "type": "tel"}], st) == []                          # a box: our bug
    assert U.no_honest_ticks([{**praise, "checked": True}], st) == []


@pytest.mark.timing                      # B6: wall-clock bound - alone after the shards
def test_a_whole_form_redrawn_while_filling_fails_cleanly_without_the_15_s_wait(live, site, browser):
    fid = add_firm(live, site, "redraw_form.html", key="redrawform")
    Handler.posts.clear()
    t = time.monotonic()
    c = _run(live, browser)
    dt = time.monotonic() - t
    assert c["failed"] == 1 and not Handler.posts                                        # never pressed
    why = _msg(live, fid)["blocked_reason"]
    assert why.startswith("their page re-drew the whole form while we filled it"), why
    assert not live.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_error' AND firm_id=?", (fid,))  # no crash
    assert live.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "form"     # one more try another day
    assert dt < 25, dt              # old code: 30 s+ of waits (B6: was 15 - CI's runners took 16.2 s, 16 Dec)


def test_card_and_report_name_the_new_quiet_skip():
    from leadbot import report
    from leadbot.webapp import cards
    assert "no_honest_answer" in S.QUIET_SKIPS and "no_honest_answer" in cards.SKIPPED
    assert "no_honest_answer" in report.BLOCKER_WORDS


# ---------------------------------------------------------------- the firms that failed before the fixes went live
def test_second_chance_only_for_choices_left_unanswered_before_the_fix_once(fctx):
    """Live (diag 20261216-app1-e/-g): wfs.uk.com 'Which sector', fernbuildingsurveyors 'Survey Type' and burstone
    'region' failed at 23:29-01:53 UTC, before the fixes went live (03:22), were given up, and the once-per-firm
    requeue had already been spent on the old code - so the fixed code never met them."""
    from datetime import datetime, timezone
    from leadbot.forms import requeue_fixed as R
    fctx.now = lambda: datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)

    def firm(name, channel="none", status="verified"):
        return fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, "
                              "is_corporate) VALUES (?,?,?,?,?,?,?,?,1)", (name, f"{name}.test", f"https://{name}.test",
                                                                           "test", status, channel, 0.5,
                                                                           f"https://{name}.test/contact"))

    def msg(fid, status, reason, at, sent_at=None):
        fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, created_at, sent_at) "
                       "VALUES (?,?,?,?,?,?,?,?)", (fid, "form", "first", "Hello", status, reason, at, sent_at))

    wfs = firm("wfs")
    msg(wfs, "failed", "browser validation stopped the form: Which sector are you in? * ('Please select an item in "
                       "the list.')", "2026-12-16 01:12:00")
    fctx.db.kv_set(f"requeued_fixed:{wfs}", "2026-12-15")                    # its one normal requeue: spent
    bur = firm("burstone")
    msg(bur, "failed", "the Send button stayed greyed out – their form didn't accept our entries (region ('Please "
                       "fill out this field.'))", "2026-12-16 00:31:00")
    later = firm("triedsince", channel="form")
    msg(later, "failed", "browser validation stopped the form: Topic ('Please select an item in the list.')",
        "2026-12-16 01:00:00")
    msg(later, "failed", "no confirmation and the form is unchanged", "2026-12-16 04:00:00")   # fixed code had its go
    other = firm("unchanged")
    msg(other, "failed", "no confirmation and the form is unchanged", "2026-12-16 01:30:00")    # not a choice left
    cap = firm("captcha")
    msg(cap, "failed", "browser validation stopped the form: captcha ('Please check this box')", "2026-12-16 01:30:00")
    done = firm("contacted", status="contacted", channel="form")
    msg(done, "failed", "browser validation stopped the form: Region ('Please select an item in the list.')",
        "2026-12-16 01:00:00")
    msg(done, "sent", None, "2026-12-16 02:00:00", "2026-12-16 02:00:00")
    fctx.db.kv_set(f"form_try:{wfs}", "2026-12-16")

    rows = R.plan_second(fctx)
    assert [r["name"] for r in rows] == ["wfs", "burstone"]
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (wfs,)) == "none"           # dry run: unchanged
    assert R.apply(fctx, rows) == {"retry": 2, "fresh": 0, "server": 0, "hand": 0}
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (wfs,)) == "form"
    assert fctx.db.kv_get(f"requeued_fixed2:{wfs}") and fctx.db.kv_get(f"form_try:{wfs}") is None
    assert R.plan_second(fctx) == [] and R.apply(fctx, rows)["retry"] == 0                     # once, never again
    # run by itself once after the release, even though the normal requeue already ran this version
    fctx.db.kv_set(R.RUN_KEY, R.RUN_VERSION)
    for k in (f"requeued_fixed2:{wfs}", f"requeued_fixed2:{bur}"):
        fctx.db.execute("DELETE FROM kv WHERE key=?", (k,))
    fctx.db.execute("UPDATE firms SET channel='none' WHERE id IN (?,?)", (wfs, bur))
    fctx.settings.dry_run = False
    assert R.auto_once(fctx) is None                                       # the normal pass: already ran
    out = R.auto_second_once(fctx)
    assert out["retry"] == 2 and fctx.db.kv_get(R.RUN2_KEY) == R.RUN2_VERSION
    assert R.auto_second_once(fctx) is None                                                    # never twice
    import inspect as _inspect
    assert "auto_second_once(ctx)" in _inspect.getsource(S.submit_due_forms)                  # the lane runs it
