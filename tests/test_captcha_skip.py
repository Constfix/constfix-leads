"""Ray (16 Dec 04:57 Tbilisi), asked whether forms with a 'confirm you're human' box stay in his CAPTCHA queue or are
skipped: "2 skip". forms.captcha_queue: false - the queue is off whatever /assist says, firms parked there are marked
'form doesn't work' (kept), human-check forms found later are skipped (channel none), never sent to Ray."""
import json
from pathlib import Path

import pytest

from leadbot.assist import core as AC
from leadbot.forms import prefilter
from leadbot.limits import Limits
from tests.test_forms import Override, fctx  # noqa: F401  fixtures

pytestmark = pytest.mark.captcha_queue_off
ROOT = Path(__file__).resolve().parents[1]


def _firm(ctx, name, channel):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, form_notes, "
                        "is_corporate) VALUES (?,?,?,?,?,?,?,?,?,1)",
                        (name, f"{name.lower()}.test", f"https://{name.lower()}.test", "test", "verified", channel, 0.5,
                         f"https://{name.lower()}.test/c", json.dumps({"captcha": True})))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_live_setting_is_skip(fctx):
    assert Limits(ROOT / "config" / "limits.yaml").get("forms", "captcha_queue") is False
    fctx.limits = Limits(ROOT / "config" / "limits.yaml")
    AC.set_on(fctx, True)                                   # even with /assist on
    assert AC.queue_allowed(fctx) is False and AC.is_on(fctx) is False
    assert AC.assist_wanted(fctx, {"has_form": True, "captcha": True}) is False


def test_parked_firms_and_items_are_closed_not_deleted(fctx):
    fctx.limits = Override(fctx.limits, {("forms", "captcha_queue"): False})
    a = _firm(fctx, "Parked", "assist")
    b = _firm(fctx, "Formy", "form")
    qid = fctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES (?,?,?,?,?)",
                         ("captcha_form", a["id"], "CAPTCHA", "{}", a["form_url"]))
    assert AC.close_queue(fctx) == 1
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (a["id"],)) == "none"
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (b["id"],)) == "form"
    assert fctx.db.scalar("SELECT status FROM ray_queue WHERE id=?", (qid,)) == "dismissed"
    assert fctx.db.scalar("SELECT COUNT(*) FROM firms") == 2
    assert AC.close_queue(fctx) == 0


def test_human_check_found_later_is_skipped(fctx):
    fctx.limits = Override(fctx.limits, {("forms", "captcha_queue"): False})
    f = _firm(fctx, "Human", "form")
    assert prefilter.mark(fctx, f, "human_check", "human check on the form page: after Send")
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (f["id"],)) == "none"


def test_queue_still_works_when_switched_on(fctx):
    fctx.limits = Override(fctx.limits, {("forms", "captcha_queue"): True})
    AC.set_on(fctx, True)
    assert AC.is_on(fctx) is True
    f = _firm(fctx, "Human", "form")
    prefilter.mark(fctx, f, "human_check", "x")
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (f["id"],)) == "assist"
