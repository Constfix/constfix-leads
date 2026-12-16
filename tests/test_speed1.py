"""SPEED1 (16 Dec, Ray 13:52 Tbilisi: 'make it much faster ... every 5 second each form gets submitted').

Forms go out as fast as the server safely allows, with the same proof accuracy: where each form's time goes (per-step
times in its event), no wait of our own between one worker's forms, more workers side by side (each on a different
website), and caps that let Ray's 1000 accepted a day through."""
import json

import pytest

import leadbot.forms.submit as S
from leadbot.forms import submit_due_forms
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)            # as test_forms_results: short grey-zone waits
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)
    return fctx


def _event(ctx, fid, types=("form_sent", "form_failed", "form_sent_unconfirmed")):
    q = ",".join("?" * len(types))
    row = ctx.db.one(f"SELECT type, data FROM events WHERE firm_id=? AND type IN ({q}) ORDER BY id DESC LIMIT 1",
                     (fid, *types))
    return row["type"], json.loads(row["data"])


# ---------------------------------------------------------------- 1. where each form's time goes
@pytest.mark.parametrize("p", ["cf7_event", "wpforms_error"])
def test_form_event_splits_its_time_into_steps(live, site, browser, p):
    fid = add_firm(live, site, f"patterns.html?p={p}", key=f"steps_{p}")
    submit_due_forms(live, 5, browser=browser, sleep=lambda s: None)
    _, ev = _event(live, fid)
    st = ev["steps"]
    assert set(st) == {"pace", "load", "fill", "wait", "prep", "confirm", "after", "total"}, st
    assert all(isinstance(v, (int, float)) and v >= 0 for v in st.values()), st
    assert st["load"] > 0 and st["confirm"] > 0
    work = st["load"] + st["fill"] + st["prep"] + st["confirm"] + st["after"]
    assert abs(work - ev["secs"]) <= 0.6, (work, ev["secs"])            # the old 'secs' = these steps added up
    assert st["total"] >= ev["secs"] - 0.3


def test_dry_run_event_has_load_and_fill(fctx, site, browser):
    fid = add_firm(fctx, site, "patterns.html?p=cf7_event", key="steps_dry")
    assert fctx.settings.dry_run
    submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    ev = json.loads(fctx.db.one("SELECT data FROM events WHERE type='form_dry_run' AND firm_id=?", (fid,))["data"])
    assert set(ev["steps"]) == {"pace", "load", "fill", "total"} and ev["steps"]["load"] > 0
