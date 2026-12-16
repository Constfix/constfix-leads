"""R3 round 4 (16 Dec, SAFETY): 7 email-lane firms had a 'no sales approaches' note from their own site (#687, #870,
#2164, #2168, #3424, #3551, #4159) and #694's site blocks bots - nothing on the email path read those notes. Now the
send gate refuses every channel for them, the checker gives them channel 'none', and an hourly reversible sweep moves
any still on a contact channel to 'none' (nothing deleted)."""
import json

import pytest

from leadbot.checker import send_gate
from leadbot.checker.check import stop_note
from leadbot.checker.recheck import sweep_no_contact, undo_no_contact
from tests.test_checker_gate import gctx, mk  # noqa: F401  (fixture)

NO_SALES = {"has_form": True, "no_solicitation": True, "usable": False}
BLOCKED = {"inspected": True, "browser_blocked": True, "usable": False, "inspect_reason": "blocked (HTTP 403)"}
BUSY = {"blocked": True, "transient": True, "reason": "busy (HTTP 429)", "has_form": False}


def test_stop_note():
    assert "no sales" in stop_note(NO_SALES)
    assert "blocks bots" in stop_note(BLOCKED)
    assert "blocks bots" in stop_note({"blocked": True, "reason": "blocked (HTTP 403)"})
    assert stop_note(BUSY) is None and stop_note({}) is None and stop_note(None) is None


@pytest.mark.parametrize("notes,channel", [(NO_SALES, "email"), (BLOCKED, "email"), (NO_SALES, "form"),
                                           (BLOCKED, "form")])
def test_gate_refuses_every_channel(gctx, notes, channel):
    fid = mk(gctx, "Vista Hive Lettings", "vistahive.co.uk", channel=channel, form_notes=json.dumps(notes),
             form_url="https://vistahive.co.uk/contact")
    ok, why = send_gate(gctx, fid, channel)
    assert not ok and "never contacted" in why                # old code: email passed


def test_a_busy_site_is_not_a_stop(gctx):
    fid = mk(gctx, "Remanco Ltd", "remanco.co.uk", form_notes=json.dumps(BUSY))
    assert send_gate(gctx, fid, "email")[0]


def test_sweep_moves_them_to_none_reversibly(gctx):
    db = gctx.db
    a = mk(gctx, "Porchlight Ltd", "porchlight.org.uk", form_notes=json.dumps(NO_SALES))
    b = mk(gctx, "Appointmoor Estates", "appointmoor.co.uk", form_notes=json.dumps(BLOCKED))
    c = mk(gctx, "Clean Estates", "cleanestates.co.uk", form_notes=json.dumps(BUSY))
    preview = sweep_no_contact(gctx, apply=False)
    assert {x["id"] for x in preview} == {a, b} and db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "email"
    sweep_no_contact(gctx)
    assert [db.scalar("SELECT channel FROM firms WHERE id=?", (i,)) for i in (a, b, c)] == ["none", "none", "email"]
    assert sweep_no_contact(gctx) == []
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='channel_changed' AND json_extract(data,'$.to')='none'") == 2
    assert undo_no_contact(gctx, a) and db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "email"
    assert not undo_no_contact(gctx, a)
