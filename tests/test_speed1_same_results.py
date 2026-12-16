"""SPEED1 (16 Dec): forms go faster with the SAME results. Every local test page below goes through the real forms lane
(real browser, real filling, real Send, real proof reading) and its outcome - the lane's count, the message's status,
proof level and reason, what reached the test server - must equal what the code before SPEED1 (master c5432e6,
release-20261216-1335) gave on the same page: tests/fixtures/forms/speed1_golden.json, recorded by running this file
on that code with SPEED1_RECORD=<path>.

Not in the list on purpose: the two pages APP1's finished work changes on purpose (blockers.html?p=group_insist: a
never-pressed form now skipped quietly instead of failed; redraw_form.html: new) - see test_app1_honest_skip."""
import json
import os
import re
from pathlib import Path

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures

# B6 (suite speed): ~7 min of real browser time; still in every full run (-m "not slow" leaves it out of quick runs).
# The pages are independent (each its own firm, posts cleared), so `--shards` may take them 10 at a time.
pytestmark = pytest.mark.slow
SHARD_CHUNK = 10
GOLDEN = Path(__file__).parent / "fixtures" / "forms" / "speed1_golden.json"
PAGES = [
    # form builders' own success / error signs, redirects, the grey zone
    *[f"patterns.html?p={p}" for p in (
        "cf7_event", "cf7_class", "wpforms", "gravity", "elementor", "ninja", "formidable", "squarespace", "wix",
        "webflow", "hubspot", "redirect_thankyou", "redirect_query", "cf7_invalid", "wpforms_error", "gravity_error",
        "elementor_error", "webflow_fail", "hubspot_error", "grey_cleared", "grey_nothing")],
    # what their server answered
    *[f"proof.html?p={p}" for p in (
        "broken", "cf7rest", "cf7rest_msg", "cf7spam_thanks", "elementor_yes", "human", "mailbroken", "near_weak",
        "nonce", "silent", "slow", "stuck", "tryagain", "waf")],
    # a thank-you that isn't proof, refusals behind a thank-you, nothing sent, mail-app forms
    "bug1_refused.html?st=200&v=link", "bug1_refused.html?st=200&v=panel", "bug1_refused.html?st=405&v=panel",
    "bug1_refused.html?st=500&v=panel", "bug1_nothing_sent.html?v=text", "bug1_nothing_sent.html?v=button",
    "bug1_mailapp.html?v=builder", "bug1_mailapp.html?v=beacon", "bug1_noours.html", "bug1_two_forms.html",
    "bug1_book_button.html", "fake_thanks.html?v=panel", "fake_thanks.html?v=link", "static_post.html",
    "app_state.html", "app_state.html?mode=silent", "cf7promise.html", "reset_after_thanks.html", "went_wrong.html",
    "error.html", "composer.html", "legacy_ok.html", "legacy_err.html",
    # honest fixes before / after Send, boxes that need a format, short boxes, multi-step forms
    *[f"fixes.html?p={p}" for p in (
        "aspnet", "aspnet_validators", "consent_js", "grey_after", "hidden_select", "js_button", "minlength",
        "phone_js", "verify_failed", "wix_blur", "wix_phone")],
    "phone_iti.html", "phone_digits.html", "phone_jqv.html?when=submit", "postcode_pattern.html",
    "length_limit.html?w=small", "shortbox.html", "tinybox.html", "multistep.html", "multistep2.html",
    "redraw.html", "contact.html", "fields.html",
]


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)            # same short waits on both codes (test_forms_results)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)
    return fctx


def _norm(s):
    """A reason without the parts that differ run to run (ports, numbers of seconds, message ids)."""
    s = re.sub(r"127\.0\.0\.1:\d+", "HOST", str(s or ""))
    return re.sub(r"\d+(?:\.\d+)? ?s\b", "N s", s)[:160]


def outcome(ctx, fid, counts) -> dict:
    m = ctx.db.one("SELECT status, proof_level, blocked_reason FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1",
                   (fid,))
    ev = ctx.db.one("SELECT type FROM events WHERE firm_id=? AND type IN ('form_sent','form_failed',"
                    "'form_sent_unconfirmed') ORDER BY id DESC LIMIT 1", (fid,))
    return {"counts": {k: v for k, v in counts.items() if isinstance(v, int) and v},
            "status": m["status"] if m else None, "proof": m["proof_level"] if m else None,
            "reason": _norm(m["blocked_reason"] if m else None), "event": ev["type"] if ev else None,
            "posted": sorted({p.split("?")[0] for p, _ in Handler.posts})}


@pytest.mark.parametrize("page", PAGES)
def test_same_result_as_before_speed1(live, site, browser, page):
    Handler.posts.clear()
    fid = add_firm(live, site, page, key="same_" + re.sub(r"\W+", "_", page))
    got = outcome(live, fid, submit_due_forms(live, 3, browser=browser, sleep=lambda s: None))
    rec = os.environ.get("SPEED1_RECORD")
    if rec:                                                   # recording on the code before SPEED1
        data = json.loads(Path(rec).read_text()) if Path(rec).exists() else {}
        data[page] = got
        Path(rec).write_text(json.dumps(data, indent=1, sort_keys=True))
        return
    want = json.loads(GOLDEN.read_text())[page]
    assert got == want, (page, got, want)
