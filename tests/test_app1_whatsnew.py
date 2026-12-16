"""APP1 (16 Dec, coordinator: "Ray wakes up wanting to see everything that changed overnight").

What's new is written on the server at each deploy (deploy/write-changelog.sh, from the release note = the release
commit's message: title, 'area:' line, text). Live notes of 15-16 Dec (tests/fixtures/changelog: four of them, copied
from the release branches) showed: titles cut at 100 characters and texts at 600 mid-word (5 of 11), and the areas
'checker', 'finder', 'app' shown as 'other'. Plus the leftovers from APP1's first task: the Forms / Live 'of N' when a
complaint halves today's cap, report text in a fallback monospace font (invalid CSS), the supply report's raw ISO time."""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from leadbot.context import UK
from leadbot.webapp import changelog as cl, data, live
from leadbot.webapp.page import HTML, JS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "updater"))
import changelog_notes as N  # noqa: E402
import core  # noqa: E402

NOTES = json.loads((ROOT / "tests" / "fixtures" / "changelog" / "release_notes.json").read_text())
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "HOME": "/tmp"}


def git(cwd, *args, **kw):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True,
                          env={**os.environ, **GIT_ENV}, **kw).stdout


def mirror(tmp_path) -> tuple[Path, dict]:
    """A bare mirror like the updater's: one release branch per real note."""
    work, bare = tmp_path / "work", tmp_path / "mirror.git"
    work.mkdir()
    git(work, "init", "-q")
    shas = {}
    for i, (tag, msg) in enumerate(sorted(NOTES.items())):
        (work / "f").write_text(str(i))
        git(work, "add", "f")
        git(work, "commit", "-q", "-F", "-", input=msg)
        sha = git(work, "rev-parse", "HEAD").strip()
        git(work, "branch", "release/" + tag[len("release-"):], sha)
        shas[tag] = sha
    git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    return bare, shas


# ------------------------------------------------------------------ release notes: whole, areas mapped
def test_real_release_notes_are_kept_whole_with_their_areas():
    m = N.parse(NOTES["release-20261216-0419"])              # title 104, text 745 characters
    assert m["title"] == ("Email lane for big block managers and Fixflo users, block managers first, cheaper AI "
                          "check, subject test") and m["area"] == "email"
    assert m["text"].endswith("Forms test three subject lines.") and len(m["text"]) > 700
    assert N.parse(NOTES["release-20261216-0506"])["area"] == "dashboard"           # 'area: app'
    assert N.parse(NOTES["release-20261216-0320"])["area"] == "leads"               # 'area: finder'
    long = N.cut("word " * 400, 1500)
    assert len(long) <= 1500 and long.endswith("word…")                             # never mid-word
    # the updater's own parser (its next deploys) agrees
    for tag, msg in NOTES.items():
        assert core.parse_tag_message(msg) == {k: v for k, v in N.parse(msg).items()}, tag
    assert core.parse_tag_message("x\narea: nonsense")["area"] == "other"


def test_every_deploy_refills_the_list_from_the_mirror_and_adds_missing_releases(tmp_path):
    bare, shas = mirror(tmp_path)
    notes = N.git_notes(str(bare))
    assert set(NOTES) <= set(notes) and notes[shas["release-20261216-0419"][:12]]["release"] == "release-20261216-0419"
    data_dir = tmp_path / "data-run"
    data_dir.mkdir()
    old = []                                                # what the old updater wrote: cut, 'other', one missing
    for tag in ("release-20261216-0506", "release-20261216-0419", "release-20261216-0320"):
        msg = NOTES[tag]
        title = msg.splitlines()[0]
        old.append({"date": "2026-12-16", "time": {"release-20261216-0506": "01:08", "release-20261216-0419":
                         "00:22", "release-20261216-0320": "00:00"}[tag], "title": title[:100],
                         "text": " ".join(msg.split())[:600], "area": "other", "version": shas[tag][:12]})
    (data_dir / "changelog.json").write_text(json.dumps(old))
    state = tmp_path / "state"
    state.mkdir()
    (state / "state.json").write_text(json.dumps({"history": [
        {"at": "2026-12-15T21:10:49Z", "tag": "release-20261215-2120", "result": "deployed"},
        {"at": "2026-12-15T23:23:35Z", "tag": "release-20261216-0320", "result": "deployed"},
        {"at": "2026-12-16T00:10:00Z", "tag": "release-20261216-0400", "result": "rolled back"}]}))
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "APP": str(tmp_path), "DATA": str(data_dir),
           "VERSION": f"release-20261216-0506 {shas['release-20261216-0506'][:12]}", "UPDATER_SRC_DIR": str(bare),
           "UPDATER_STATE_DIR": str(state)}
    r = subprocess.run(["bash", str(ROOT / "deploy" / "write-changelog.sh"), "The web app is your home: Settings, "
                        "Messages, Reports, Quotes, one-line notifications; more block ma", "cut", "other"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    got = cl.read_changelog(data_dir)
    assert [e["release"] for e in got] == ["release-20261216-0506", "release-20261216-0419",
                                           "release-20261216-0320", "release-20261215-2120"]     # once each, newest first
    by = {e["release"]: e for e in got}
    assert by["release-20261216-0506"]["title"].endswith("more block managers") and by["release-20261216-0506"]["area"] == "dashboard"
    assert by["release-20261216-0419"]["text"].endswith("Forms test three subject lines.")
    assert by["release-20261216-0320"]["area"] == "leads"
    assert by["release-20261215-2120"]["when"] == "Tue 15 Dec 21:10 UK"           # added from the history, UK time
    v = cl.read_version(data_dir)
    assert v["release"] == "release-20261216-0506" and v["deployed"].endswith(" UK") and v["version"] == shas[
        "release-20261216-0506"][:12]
    # no mirror (or git missing): still writes, nothing lost
    env["UPDATER_SRC_DIR"] = str(tmp_path / "nope")
    r = subprocess.run(["bash", str(ROOT / "deploy" / "write-changelog.sh"), "Hand entry", "Text", "app"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and cl.read_changelog(data_dir)[0]["title"] == "Hand entry"
    assert len(cl.read_changelog(data_dir)) == 4                                   # same release: the newest kept


# ------------------------------------------------------------------ the page
def test_whats_new_groups_today_yesterday_and_earlier(tmp_path):
    (tmp_path / "changelog.json").write_text(json.dumps([
        {"date": "2026-12-16", "time": "01:46", "title": "A", "text": "a", "area": "app", "release": "release-20261216-0542"},
        {"date": "2026-12-15", "time": "19:53", "title": "B", "text": "b", "area": "finder"},
        {"date": "2026-12-12", "time": "10:00", "title": "C", "text": "c", "area": "forms"},
        {"date": "2026-12-16", "time": "02:10", "title": "D", "text": "d", "area": "forms", "release": "<b>x"}]))
    out = data.changelog(None, {}, datetime(2026, 12, 16, 7, 0, tzinfo=UK), False, tmp_path)
    assert [(e["title"], e["group"]) for e in out["entries"]] == [("D", "today"), ("A", "today"), ("B", "yesterday"),
                                                                 ("C", "earlier")]
    assert out["since_yesterday"] == 3
    a = out["entries"][1]
    assert a["area"] == "dashboard" and a["when"] == "Wed 16 Dec 01:46 UK" and a["release"] == "release-20261216-0542"
    assert out["entries"][2]["area"] == "leads" and out["entries"][0]["release"] == ""          # odd release dropped
    for needle in ('card(`Today (${t.length})`', 'card(`Yesterday (${y.length})`', "older update", "Times are UK",
                   "the update of"):
        assert needle in JS, needle


def test_health_strip_hides_an_empty_updated_label():
    assert 'H.version && (H.version.deployed || H.version.version !== "unknown")' in JS


# ------------------------------------------------------------------ leftovers
def test_forms_and_live_show_the_halved_cap_after_a_complaint(ctx):
    ctx.db.kv_set("forms_cap_halved_on", "2026-12-15")
    conn = data.connect_ro(ctx.settings.db_path)
    now = datetime(2026, 12, 15, 15, 0, tzinfo=UK)
    lim = {"forms": {"start_per_day": 500, "window": {"days": list(range(7)), "start": "00:00", "end": "24:00"}}}
    f = data.forms_tab(conn, lim, now, False)
    assert (f["target"], f["normal_target"], f["halved"]) == (250, 500, True)
    assert live.counters(conn, lim, now, False)["forms_target"] == 250
    assert data.timeline(conn, lim, now, False)["target"] == 250
    t = data.today(conn, lim, now, False)["forms"]
    assert t["cap"] == 250 and t["halved"]
    assert data.forms_tab(conn, lim, datetime(2026, 12, 16, 9, 0, tzinfo=UK), False)["target"] == 500   # next day
    assert "halved to ${+F.target}" in JS and "f.cap ?? f.target" in JS and "forms_halved" in JS


def test_report_text_uses_the_page_font_and_the_supply_time_is_readable(ctx):
    assert "font:12px/1.4 inherit" not in HTML and "font-family:inherit" in HTML     # the invalid rule was dropped
    from leadbot import supply
    ctx.now = lambda: datetime(2026, 12, 16, 1, 29, tzinfo=UK)
    first = supply.report(ctx).splitlines()[0]
    assert first == "Supply report Wed 16 Dec 01:29 (UK)"


def test_messages_list_shows_one_icon_per_message():
    # titles that start with their own emoji ('📊 Daily report') no longer get the kind's icon too ('📊 📊')
    assert "/^[\\p{L}\\p{N}]/u.test(String(x.title" in JS
