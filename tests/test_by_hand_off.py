"""Ray (16 Dec 04:04 Tbilisi): "what is this everything i need to send by hand and its not automater? i never asked
for this". The send-by-hand list is OFF live (forms.by_hand_list: false): nothing is added, the open items are closed
(kept, never deleted), a form the bot can't send is marked 'form doesn't work' (channel none), and nothing lands on
Ray. Also the Forms card (04:09): submitted + accepted at the top, the forms' own 24/7 hours, the version label."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import leadbot.forms.submit as S
from leadbot.context import UK
from leadbot.forms import by_hand, prefilter
from leadbot.limits import Limits
from tests.test_forms import Override, fctx  # noqa: F401  fixtures

pytestmark = pytest.mark.by_hand_off
ROOT = Path(__file__).resolve().parents[1]


def _firm(ctx, name, channel="form"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
                        "VALUES (?,?,?,?,?,?,?,?,1)", (name, f"{name.lower()}.test", f"https://{name.lower()}.test",
                                                      "test", "verified", channel, 0.5, f"https://{name.lower()}.test/c"))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_live_setting_is_off():
    lim = Limits(ROOT / "config" / "limits.yaml")
    assert lim.get("forms", "by_hand_list") is False
    assert by_hand.enabled(lim) is False
    assert by_hand.enabled(Override(lim, {("forms", "by_hand_list"): True})) is True
    assert by_hand.enabled(None) is True                                    # older stubs without the key: on


def test_nothing_is_added_and_the_list_is_empty(fctx):
    f = _firm(fctx, "Acme")
    assert by_hand.add(fctx, f, "their firewall turned the form away (HTTP 403)", f["form_url"], None) == 0
    assert not fctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='form_by_hand'")
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_by_hand_off' AND firm_id=?", (f["id"],)) == 1
    t = by_hand.todays(fctx.db.conn, fctx.limits, fctx.now())
    assert t["items"] == [] and t["waiting"] == 0 and t.get("off") is True
    assert by_hand.summary_line(fctx) is None
    from leadbot.webapp import cards
    assert cards.send_by_hand(fctx.db.conn, fctx.limits, fctx.now(), False)["items"] == []


def test_open_items_are_closed_never_deleted(fctx):
    f = _firm(fctx, "Old", channel="ray")
    qid = fctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES (?,?,?,?,?)",
                         ("form_by_hand", f["id"], "Send by hand: Old", json.dumps({"why": "x"}), f["form_url"]))
    other = _firm(fctx, "Elsewhere", channel="email")
    fctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, detail, url) VALUES (?,?,?,?,?)",
                   ("captcha_form", other["id"], "CAPTCHA", "{}", other["form_url"]))
    assert by_hand.close_open(fctx) == 1
    assert fctx.db.scalar("SELECT status FROM ray_queue WHERE id=?", (qid,)) == "dismissed"      # kept
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (f["id"],)) == "none"
    assert fctx.db.scalar("SELECT status FROM ray_queue WHERE kind='captcha_form'") == "open"   # other queues untouched
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (other["id"],)) == "email"
    assert by_hand.close_open(fctx) == 0


def test_a_form_the_bot_cannot_send_is_just_marked_broken(fctx):
    f = _firm(fctx, "Walled")
    to = S._reroute(fctx, f, {}, False, "their firewall turned the form away (HTTP 403)", True)
    assert to == "none"
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (f["id"],)) == "none"
    assert not fctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='form_by_hand'")
    assert S.LANE[to] == "their form is marked broken"


def test_prefilter_marks_broken_forms_without_a_list(fctx):
    f = _firm(fctx, "Broken")
    assert prefilter.mark(fctx, f, "broken", "their own form mail is broken")
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (f["id"],)) == "none"
    assert not fctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='form_by_hand'")
    why = prefilter.gate_block(fctx, f["id"])
    assert why and "send-by-hand" not in why
    assert prefilter.channel_for({"mailto": True}, fctx) is None
    since = (fctx.now() - timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    line = prefilter.filtered_line(fctx.db, since, hand_on=False)
    assert line and line.endswith("1 mailto/broken → skipped (their form doesn't work)")


def test_per_day_zero_means_zero():
    class L:
        def get(self, *k, default=None):
            return 0
    assert by_hand.per_day(L()) == 0


def test_version_file_with_release_tag_reads_the_sha(tmp_path):
    import os
    import subprocess
    app, data = tmp_path / "app", tmp_path / "data"
    app.mkdir()
    (app / "VERSION").write_text("release-20261216-0405 1a2b3c4d5e6f\n")
    env = {**os.environ, "APP": str(app), "DATA": str(data)}
    env.pop("VERSION", None)
    r = subprocess.run(["bash", str(ROOT / "deploy" / "write-changelog.sh"), "--version-only"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    from leadbot.webapp.changelog import read_version
    assert read_version(data)["version"] == "1a2b3c4d5e6f"


def test_forms_card_uses_the_forms_hours_and_shows_submitted(fctx):
    import sqlite3
    from leadbot.webapp import data as D
    from leadbot.webapp import page
    f = _firm(fctx, "Sent")
    for i, st in enumerate(("sent", "sent", "failed")):
        t = f"2026-12-16 00:0{i + 1}:00"
        fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, clicked_at) "
                       "VALUES (?,?,?,?,?,?,?,?)", (f["id"], "form", "first", "Hello", st,
                                                  t if st == "sent" else None, t, t))   # LEAD3: clicked rows
    c = sqlite3.connect(fctx.db.path)
    c.row_factory = sqlite3.Row
    import yaml
    lim = yaml.safe_load((ROOT / "config" / "limits.yaml").read_text())          # live: forms 24/7 (the app's dict)
    F = D.forms_tab(c, lim, datetime(2026, 12, 16, 0, 8, tzinfo=UK), dry_run=False)
    assert F["end_label"] == "midnight" and F["window"] == "open"          # not 'opens 08:00' (email hours)
    assert F["tried"] == 3 and F["per_hour"] > 0                            # a rate before any finished run
    assert "submitted</span> · ${F.done}" in page.JS and "By ${esc(F.end_label" in page.JS
    assert "your list or CAPTCHA queue" not in page.JS
