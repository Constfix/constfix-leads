"""APP1 (16 Dec, live forms speed): a box the site's script re-draws (React-style) is a new element without our
marker. Every later look-up by the old marker waited the page's 15 s default, twice per form (~30 s: platform.life /
aohomelettings). Now the re-draw is seen at once, the replacement is re-found (bounded: REDRAW_TRIES within
REDRAW_WAIT_MS) and typed into; with no clear replacement the box is skipped at once and answered again before Send,
as before. Measured on these fixtures (old -> new): after the first key press elsewhere 33.3 -> 2.8 s, on focus
33.3 -> 2.9 s, after its validation 18.2 -> 2.7 s, renamed replacement 33.2 -> 5.3 s, re-drawn on focus without
focus 33.4 -> 3.0 s, re-drawn on every focus 77.9 -> 5.6 s; the same result every time (sent / failed, the same reason,
the same proof level, the same answers posted)."""
import json
import time

import pytest

import leadbot.forms.submit as S
from leadbot.facts import OPT_OUT_LINE
from leadbot.forms import browser as B
from leadbot.forms import submit_due_forms
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures

FAST_S = 15.0           # the old code took 18-33 s on each of these pages; the new one ~3 s (slack for a loaded box)


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    return fctx


def _send(ctx, browser, site, page):
    fid = add_firm(ctx, site, page, key=page.split(".")[0])
    t = time.monotonic()
    c = submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)
    dt = time.monotonic() - t
    m = ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))
    ev = ctx.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))
    return c, m, (json.loads(ev["data"]) if ev else {}), dt, dict(Handler.posts).get("/submit") or {}


@pytest.mark.parametrize("page,note", [
    ("redraw.html", "re-drew the message box before we typed: answered the new one"),          # first key press
    ("redraw_focus.html", "re-drew the message box as we typed: answered the new one"),        # its own focus
    ("redraw_validate.html", "re-drew the message box after its check: found the new one")])   # its validation
def test_a_redrawn_message_box_is_found_again_fast_and_the_result_is_unchanged(live, site, browser, page, note):
    c, m, ev, dt, posted = _send(live, browser, site, page)
    assert c["sent"] == 1 and m["status"] == "sent" and m["blocked_reason"] is None
    assert m["proof_level"] == "page"                                    # same proof as before the change
    assert posted["name"] == "Ray" and posted["email"] == "sales@constfix.co.uk"
    assert posted["message"].startswith("Hello") and OPT_OUT_LINE.split()[0] in posted["message"]
    assert any(note in f for f in ev["fixes"]), ev["fixes"]
    assert dt < FAST_S, dt


def test_a_box_redrawn_on_focus_without_focus_still_gets_our_message(live, site, browser):
    c, m, ev, dt, posted = _send(live, browser, site, "redraw_focus_lost.html")     # old: 33.4 s, same result
    assert c["sent"] == 1 and m["proof_level"] == "page" and posted["message"].startswith("Hello")
    assert dt < FAST_S, dt


def test_a_box_redrawn_on_every_focus_fails_exactly_as_before_without_the_waits(live, site, browser):
    """A widget that re-mounts the box on every focus (typing never lands): the same honest failure as before -
    old code 77.9 s, now ~6 s (live 16 Dec: such look-ups waited 15 s each, two failed whole forms)."""
    c, m, ev, dt, posted = _send(live, browser, site, "redraw_every_focus.html")
    assert c["failed"] == 1 and m["status"] == "failed" and m["proof_level"] == "failed"
    assert m["blocked_reason"].startswith("browser validation stopped the form: Message") and "left empty: Message" \
        in m["blocked_reason"]
    assert not live.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_error'")       # never a crash
    assert dt < 25, dt


def test_no_clear_replacement_is_skipped_at_once_and_answered_before_send(live, site, browser):
    c, m, ev, dt, posted = _send(live, browser, site, "redraw_rename.html")       # the new box has another name
    assert c["sent"] == 1 and m["proof_level"] == "page"
    assert posted.get("msg") and "message" not in posted     # answered again before Send (unblock.fill_empty), as
    # before the change - which answer fill_empty picks for a box with no label is unchanged and not tested here
    assert any("answered again before Send" in f for f in ev["fixes"]), ev["fixes"]
    assert dt < FAST_S, dt


def test_two_candidates_are_never_guessed_and_the_wait_is_bounded(browser):
    page = B.new_page(browser)
    try:
        page.set_content("<form data-lbf='0'><textarea name='message'></textarea><textarea name='message'></textarea>"
                         "<input name='email' data-lb='1'></form>")
        fr = page.main_frame
        loc = fr.locator('[data-lb="7"]')
        t = time.monotonic()
        assert S._redrawn(fr, loc, {"i": "7", "tag": "textarea", "name": "message", "id": "", "f": "0"}) == "missing"
        assert fr.evaluate("() => document.querySelectorAll('[data-lb=\"7\"]').length") == 0     # nothing marked
        assert S._redrawn(fr, loc, {"i": "7", "tag": "textarea", "name": "nope", "id": "", "f": "0"}) == "missing"
        assert time.monotonic() - t < S.REDRAW_WAIT_MS / 1000 + 3                 # bounded: one REDRAW_WAIT_MS
        page.evaluate("() => document.querySelectorAll('textarea')[1].remove()")
        assert S._redrawn(fr, loc, {"i": "7", "tag": "textarea", "name": "message", "id": "", "f": "0"}) == "found"
        assert S._redrawn(fr, loc, None) == "there" and loc.count() == 1          # it carries our marker now
        assert S._redrawn(fr, fr.locator('[data-lb="9"]'), None) == "missing"     # nothing known about it: skipped
    finally:
        B.close_page(page)
    assert S.REDRAW_WAIT_MS <= 3000 and 1 <= S.REDRAW_TRIES <= 10 and S.BOX_JS_TIMEOUT_MS <= 3000
