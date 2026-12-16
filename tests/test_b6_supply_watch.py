"""B6 (16 Dec): `leadbot supply --watch` - per day for the last 7 days: new form-ready firms by source, forms tried /
accepted (first vs rotation, the rotation forms split by the gap since the firm's last touch: 7-13 days = the 7-day
rotation wave), stops + complaints per 100 touches. Read-only, allowlisted for the diag channel."""
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

from leadbot import supply as S
from leadbot import supply_watch as W
from leadbot.context import UK

NOW = datetime(2026, 12, 16, 14, 0, tzinfo=UK)          # Wed 16 Dec (UK = UTC in December)


def firm(ctx, name, source="companies_house"):
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, channel) VALUES (?,?,?,?,?,?)",
                   (name, f"{name}.co.uk", f"https://www.{name}.co.uk/", source, "verified", "form"))
    return ctx.db.scalar("SELECT id FROM firms WHERE domain=?", (f"{name}.co.uk",))


def event(ctx, typ, fid, ts, **data):
    ctx.db.execute("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                   (ts, typ, fid, "test", json.dumps(data) if data else None))


def form(ctx, fid, kind, t, status="sent", proof="server", variant=None, clicked=True):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, clicked_at, proof_level, "
                   "variant, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (fid, "form", kind, "hello", status, t if status == "sent" else None, t if clicked else None,
                    proof, variant, t))


def email(ctx, fid, t, kind="first"):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at) "
                   "VALUES (?,?,?,?,?,?,?)", (fid, "email", kind, "hello", "sent", t, t))


def reply(ctx, fid, addr, cat, t):
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, received_at) "
                   "VALUES (?,?,?,?,?,?)", (fid, "sales@constfix.co.uk", addr, "Re: hello", cat, t))


@pytest.fixture
def week(ctx):
    ctx.now = lambda: NOW
    a, b, c = firm(ctx, "alpha"), firm(ctx, "bravo", "directory:safeagent"), firm(ctx, "charlie", "directory:safeagent")
    d, e = firm(ctx, "delta", "brave:q"), firm(ctx, "echo", "ico")
    event(ctx, "verified", a, "2026-12-16 09:00:00", channel="form")
    event(ctx, "verified", a, "2026-12-16 11:00:00", channel="form")             # the same firm twice: once
    event(ctx, "verified", b, "2026-12-16 09:30:00", channel="form")
    event(ctx, "verified", c, "2026-12-15 09:30:00", channel="form")
    event(ctx, "verified", d, "2026-12-16 10:00:00", channel="email")            # an email firm: not form-ready
    event(ctx, "verified", e, "2026-12-08 10:00:00", channel="form")             # before the 7 days
    event(ctx, "form_found_again", d, "2026-12-14 10:00:00")
    f1, f2, f3 = firm(ctx, "fox1"), firm(ctx, "fox2"), firm(ctx, "fox3")
    form(ctx, f1, "first", "2026-12-16 10:00:00")                                # accepted (server said yes)
    form(ctx, f2, "first", "2026-12-16 10:05:00", status="failed", proof="failed")  # a click, not accepted
    form(ctx, f3, "first", "2026-12-16 10:10:00", proof="unconfirmed")           # 'not sure': not accepted
    form(ctx, f3, "first", "2026-12-16 10:20:00", variant="assist")              # Ray's CAPTCHA queue: not ours
    r7, r7b, r14 = firm(ctx, "rot7"), firm(ctx, "rot7b"), firm(ctx, "rot14")
    form(ctx, r7, "first", "2026-12-08 10:00:00")                                # 8 days before
    form(ctx, r7, "rotation", "2026-12-16 11:00:00")                             # the wave, accepted
    form(ctx, r7b, "first", "2026-12-01 10:00:00")
    ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES "
                   "('rot7b.co.uk', 'Rot7b', 'email', '2026-12-07', 'ray_sent')")   # Ray's own email: 9 days
    form(ctx, r7b, "rotation", "2026-12-16 11:10:00", status="failed", proof="failed")
    form(ctx, r14, "first", "2026-12-01 10:00:00")
    form(ctx, r14, "rotation", "2026-12-16 11:20:00")                            # 15 days: due under 14 days too
    email(ctx, d, "2026-12-16 08:30:00")
    email(ctx, e, "2026-12-16 08:40:00", kind="followup")
    email(ctx, e, "2026-12-16 08:50:00", kind="apology")                         # not a cold touch
    reply(ctx, r7, "info@rot7.co.uk", "stop", "2026-12-16 12:00:00")             # after the wave form
    reply(ctx, f1, "office@fox1.co.uk", "complaint", "2026-12-16 12:30:00")
    event(ctx, "form_complaint", f1, "2026-12-16 12:31:00")                      # the same complaint: once
    event(ctx, "ray_inbox_stop", None, "2026-12-15 15:00:00", kind="stop", domain="charlie.co.uk")
    return ctx


def test_rotation_forms_are_split_by_the_gap_since_the_last_touch(week):
    rows = {(r["firm_id"], r["cls"]): r for r in W.form_clicks(week, "2026-12-10 00:00:00", "2026-12-17 00:00:00")}
    ids = {n: week.db.scalar("SELECT id FROM firms WHERE name=?", (n,)) for n in ("rot7", "rot7b", "rot14", "fox3")}
    assert (ids["rot7"], "rot7") in rows and rows[(ids["rot7"], "rot7")]["acc"] == 1
    assert (ids["rot7b"], "rot7") in rows and rows[(ids["rot7b"], "rot7")]["acc"] == 0       # Ray's 7 Dec email
    assert (ids["rot14"], "rot14") in rows
    assert len([r for r in rows.values() if r["firm_id"] == ids["fox3"]]) == 1                # assist row left out


def test_watch_counts_one_day_right(week):
    data = W.collect(week)
    assert [d["day"] for d in data["days"]] == [f"2026-12-{d:02d}" for d in range(10, 17)]
    t = data["days"][-1]
    assert t["new"] == {"companies_house": 1, "safeagent": 1}
    assert t["forms"]["first"] == (1, 3) and t["forms"]["rot7"] == (1, 2) and t["forms"]["rot14"] == (1, 1)
    assert t["tried"] == 6 and t["accepted"] == 3 and t["emails"] == 2                       # apology: no touch
    assert t["stops"] == 1 and t["complaints"] == 1 and t["after_rot7"] == 1
    y = data["days"][-2]
    assert y["new"] == {"safeagent": 1} and y["stops"] == 1 and y["tried"] == 0
    assert data["days"][-3]["again"] == 1 and data["days"][0]["new"] == {}


def test_watch_text_is_compact_and_says_the_wave(week):
    text = W.watch(week)
    lines = text.splitlines()
    assert lines[0].startswith("Supply watch Wed 16 Dec 14:00 (UK) - last 7 days")
    assert len(lines) == 1 + 7 + 2
    today = lines[7]
    assert today.startswith("Wed 16 Dec (so far): new form-ready 2 (companies_house 1, safeagent 1)")
    assert "first 1/3 (33%)" in today and "rotation 7-13 d 1/2 (50%)" in today and "14 d+ 1/1 (100%)" in today
    assert "stop 1, complaint 1 / 8 touches = 25.0/100 (1 after a 7-13 d rotation form)" in today
    assert lines[5].startswith("Mon 14 Dec: new form-ready 0 +1 back to forms")
    assert lines[6].startswith("Tue 15 Dec: new form-ready 1 (safeagent 1)") and "stop 1, complaint 0 / 0 touches" in lines[6]
    assert lines[8].startswith("7 days: new form-ready 3 (safeagent 2, companies_house 1) +1 back to forms")
    assert lines[9] == ("7-day rotation wave (forms due only because of the 7-day rotation) since Wed 16 Dec: 2 tried, "
                        "1 accepted (50%) vs first forms 33% · 1 stop / complaint after a wave form (50.0 per 100 "
                        "wave forms)")


def test_watch_is_read_only_and_runs_from_the_command_line(week, capsys):
    from leadbot.audit import RODB
    from leadbot.tools.forms_rate import RoCtx
    ro = RoCtx(RODB(week.settings.db_path), week.limits, week.settings, now=NOW)
    assert W.watch(ro) == W.watch(week)                    # any write on the read-only database would raise
    assert S.main(["--watch", "--db", str(week.settings.db_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Supply watch ") and "7-day rotation wave" in out


def test_an_empty_database_gives_zeros_not_errors(ctx):
    ctx.now = lambda: NOW
    text = W.watch(ctx)
    assert "new form-ready 0" in text and "first 0/0" in text and "no rotation form with a 7-13 day gap yet" in text


def test_source_labels():
    assert W.source_label("directory:safeagent") == "safeagent" and W.source_label("companies_house:68320") == \
        "companies_house" and W.source_label(None) == "unknown" and W.source_label("ch_bulk") == "ch_bulk"


def test_watch_is_on_the_diag_allowlist_and_nothing_else_is_added():
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_b6watch", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b6watch"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot supply --watch\n")] == [["supply", "--watch"]]
    for bad in ("leadbot supply --watch --apply", "leadbot supply --watch --db /x", "leadbot supply --watch 7"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_only_real_complaints_are_counted(week):
    """Live 15 Dec: 'complaint 5' while the replies table held 0 complaints that day (1 stop reply + 12 stops from
    Ray's own inbox, some keyword-sorted 'complaint'). A complaint is a reply classified 'complaint' or a do-not-contact
    row the bot's own complaint handlers wrote - never Ray's inbox keyword guess, never Ray's exclusion lists."""
    ctx = week
    for i in range(5):
        event(ctx, "ray_inbox_stop", None, f"2026-12-15 1{i}:00:00", kind="complaint", domain=f"inbox{i}.co.uk")
    ctx.db.execute("INSERT INTO suppression(kind, value, reason, source, created_at) VALUES "
                   "('domain', 'excluded-b6.co.uk', 'complained about touting for trade', 'seed', "
                   "'2026-12-15 09:00:00')")                                    # Ray's exclusion list
    day = {d["day"]: d for d in W.collect(ctx)["days"]}["2026-12-15"]
    assert day["complaints"] == 0 and day["stops"] == 6                           # 5 inbox + the earlier charlie stop
    fid = firm(ctx, "grumpy")
    ctx.db.execute("INSERT INTO suppression(kind, value, reason, source, created_at) VALUES "
                   "('domain', 'grumpy.co.uk', 'complained about form', 'forms', '2026-12-15 16:00:00')")
    event(ctx, "form_complaint", fid, "2026-12-15 16:00:01")
    day = {d["day"]: d for d in W.collect(ctx)["days"]}["2026-12-15"]
    assert day["complaints"] == 1                                                 # the bot's own complaint row, once
