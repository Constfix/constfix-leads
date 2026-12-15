"""Agent 8: replay of the first live day (Tue 15 Dec 2026) on a database shaped like the live one, in fake time.

Seeded: 300 verified form firms (20 show a CAPTCHA on the live page, 50 were emailed by Ray in the last 30 days),
270 verified email firms (50 emailed by Ray), 1,081 firms from Ray's 8-10 Dec form runs (mixed statuses; the ones
whose form reached them rotate from 22 Dec; Failed/CAPTCHA ones never reached them) and 850 'ray_sent' rows from
Ray's own sales@ Sent mail. Then one 08:00-17:30 day: the forms lane (real logic, browser stubbed, its own
thread in production, so its own timeline here) and the main lane (spam check every 10 minutes from 07:30, cold
email every 2 minutes) on the same fake clock.

Confirms: at most 250 forms; at most 50 emails from sales@, none before a spam-check test landed in the Inbox;
no rotation firm before 22 Dec; nobody Ray emailed in the last 30 days touched; no CAPTCHA form submitted;
every send inside Mon-Fri 08:00-17:30. Prints an hourly table (run with -s)."""
from __future__ import annotations

import imaplib
import smtplib
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from leadbot.checker import apis, gate
from leadbot.config import Mailbox
from leadbot.context import UK
from leadbot.http import PoliteFetcher
from tests.test_e2e_fortnight import CFG, REG, SIM, FakeIMAP, FakeSMTP, Mail, fetch_handler
from tests.test_e2e_load import stub_forms_lane

DAY = datetime(2026, 12, 15, tzinfo=UK)                    # Tuesday: the first live day


def _uk(ts: str) -> datetime:
    return datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK)


def seed(db) -> dict:
    """A database shaped like the live one. Returns the interesting id sets."""
    form_ids, email_ids, used_ids = [], [], []
    notes = '{"has_form": true, "usable": true, "form_kind": "general", "captcha": false}'

    def firm(name, dom, channel, status, source, score):
        return (name, dom, f"https://{dom}/", "core", source, status, channel,
                f"https://{dom}/contact-us" if channel == "form" else None, notes if channel == "form" else None,
                1, f"{name.replace(' Ltd', '')} manages 40 blocks across Hackney",
                "We manage 40 blocks across Hackney.", f"https://{dom}/about", score)

    cols = ("name, domain, website, segment, source, status, channel, form_url, form_notes, is_corporate, fact_text, "
            "fact_quote, fact_url, score")
    rows = []
    for i in range(300):
        rows.append(firm(f"Liveform{i:03d} Block Management Ltd", f"liveform{i:03d}.test", "form", "verified", "osm",
                         1 + (i % 7) / 10))
    for i in range(270):
        rows.append(firm(f"Livemail{i:03d} Block Management Ltd", f"livemail{i:03d}.test", "email", "verified", "osm",
                         1 + (i % 5) / 10))
    statuses = ["verified"] * 600 + ["found"] * 300 + ["rejected"] * 181
    for i, st in enumerate(statuses):
        rows.append(firm(f"Used{i:04d} Lettings Ltd", f"used{i:04d}.test", "form" if st == "verified" else None, st,
                         "forms_used", 0.9))
    db.conn.executemany(f"INSERT INTO firms({cols}) VALUES ({','.join('?' * 14)})", rows)
    ids = {r["domain"]: r["id"] for r in db.all("SELECT id, domain FROM firms")}
    form_ids = [ids[f"liveform{i:03d}.test"] for i in range(300)]
    email_ids = [ids[f"livemail{i:03d}.test"] for i in range(270)]
    used_ids = [ids[f"used{i:04d}.test"] for i in range(len(statuses))]
    # one in three is a generic inbox (sales@ sends those at most a third of its cap), the rest a named person
    db.conn.executemany(
        "INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind, published_on_own_site, "
        "mx_ok, verify_status) VALUES (?,?,?,?,?,?,1,1,'good')",
        [(fid, ("office" if i % 3 == 0 else f"sam.lee{i}") + "@" + f"livemail{i:03d}.test",
          None if i % 3 == 0 else "Sam", int(i % 3 == 0), f"https://livemail{i:03d}.test/contact-us", "own_site")
         for i, fid in enumerate(email_ids)])
    # Ray's 8-10 Dec form runs: 3 in 4 reached them (sent / probably sent / filled), 1 in 4 never did
    hist, reached, not_reached = [], set(), set()
    for i, fid in enumerate(used_ids):
        day = f"2026-12-{8 + i % 3:02d}"
        src = "forms_used:worked_not_sent" if i % 4 == 3 else ("forms_used:sent", "forms_used:probably_sent",
                                                                "forms_used:filled_for_ray")[i % 3]
        (not_reached if src.endswith("worked_not_sent") else reached).add(fid)
        hist.append((f"used{i:04d}.test", f"Used{i:04d} Lettings Ltd", "form", day, src, 0))
    # Ray's own sales@ mail: 50 form firms + 50 email firms in the last 29 days, 750 other domains over 60 days
    ray_form, ray_email = set(form_ids[::6][:50]), set(email_ids[::5][:50])
    by_id = {v: k for k, v in ids.items()}
    for k, fid in enumerate(sorted(ray_form | ray_email)):
        day = (DAY - timedelta(days=1 + k % 29)).date().isoformat()
        hist.append((by_id[fid], None, "email_ray", day, "ray_sent", 0))
    for k in range(750):
        hist.append((f"elsewhere{k:03d}.test", None, "email_ray", (DAY - timedelta(days=1 + k % 60)).date().isoformat(),
                     "ray_sent", 0))
    db.conn.executemany("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                        "VALUES (?,?,?,?,?,?)", hist)
    if hasattr(db, "backfill_name_keys"):
        db.backfill_name_keys()
    used_verified = {fid for fid in used_ids if db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "verified"}
    return {"form": form_ids, "email": email_ids, "ray_form": ray_form, "ray_email": ray_email,
            "captcha": set(form_ids[1::15][:20]) - ray_form, "rotation": reached & used_verified,
            "used_not_reached": not_reached & used_verified,
            "ray_sent_rows": db.scalar("SELECT COUNT(*) FROM contact_history WHERE source='ray_sent'")}


@pytest.fixture
def live(ctx, monkeypatch, tmp_path):
    REG.clear()
    Mail.accounts = {}
    FakeSMTP.sent = []
    gate._conns.clear()
    SIM["now"] = DAY.replace(hour=7)
    CFG["sales"] = str(ctx.limits.get("identity", "reply_to")).lower()
    ctx.now = lambda: SIM["now"]
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(fetch_handler), follow_redirects=True))
    ctx.settings.dry_run = False
    s = CFG["sales"]
    ctx.settings.sales_mailbox = Mailbox(s, "smtp.test", 587, "imap.test", 993, s, "pw", "sales")
    ctx.settings.outreach_mailboxes = []
    ctx.settings.seed_inboxes = [Mailbox(CFG["seed"], "smtp.test", 587, "imap.test", 993, CFG["seed"], "pw", "seed")]
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(gate, "_imap_factory", FakeIMAP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return ctx


def test_first_live_day_replay(live, monkeypatch):
    ctx, db = live, live.db
    from leadbot.forms.submit import submit_due_forms
    from leadbot.outreach_mail import daily_caps, run_placement_tests, send_due
    from tests.test_e2e_load import FakeTime

    ids = seed(db)
    assert ids["ray_sent_rows"] == 850
    from leadbot.forms.caps import forms_cap_today
    from leadbot.forms.submit import forms_window, pick_firms
    submits = stub_forms_lane(ctx, monkeypatch, captcha_ids=frozenset(ids["captcha"]))
    end = DAY.replace(hour=17, minute=30)                                  # email: send_window (Mon-Fri 08:00-17:30)
    fwin = forms_window(ctx)                                               # forms: their own window (24/7 since 15 Dec)
    f_start = DAY.replace(hour=0, minute=0) + timedelta(hours=int(fwin["start"][:2]), minutes=int(fwin["start"][3:]))
    f_end = DAY.replace(hour=0, minute=0) + timedelta(hours=int(fwin["end"][:2]), minutes=int(fwin["end"][3:]))
    cap = forms_cap_today(ctx)

    # ---- forms lane (its own thread in production): the whole forms window, once a minute, max 10 a run
    SIM["now"] = f_start
    runs = 0
    while SIM["now"] < f_end - timedelta(seconds=60):
        before = SIM["now"]
        submit_due_forms(ctx, 10, sleep=FakeTime.sleep)
        runs += 1
        assert runs < 24 * 60 + 10, "the forms lane is spinning"
        if SIM["now"] - before < timedelta(seconds=60):
            SIM["now"] = before + timedelta(seconds=60)
    ran_out = not pick_firms(ctx, 1)                                       # nothing eligible left today

    # ---- main lane: spam check every 10 minutes from 07:30, cold email every 2 minutes in the window
    SIM["now"] = DAY.replace(hour=7, minute=30)
    cap_before_test = sum(daily_caps(ctx).values())                       # no spam-check result yet today
    first_inbox, caps_seen = None, []
    while SIM["now"] < DAY.replace(hour=18):
        t = SIM["now"]
        if t.minute % 10 == 0:
            run_placement_tests(ctx)
            if first_inbox is None:
                r = db.one("SELECT checked_at FROM placement_tests WHERE result='inbox' ORDER BY checked_at LIMIT 1")
                first_inbox = _uk(r["checked_at"]) if r else None
        if t.minute % 2 == 0 and DAY.replace(hour=8) <= t < end:
            caps_seen.append(sum(daily_caps(ctx).values()))
            send_due(ctx)
        SIM["now"] = t + timedelta(minutes=1)

    # ---- what went out
    forms = [(_uk(r["sent_at"]), r["firm_id"]) for r in db.all(
        "SELECT firm_id, sent_at FROM messages WHERE channel='form' AND status='sent' AND sent_at IS NOT NULL")]
    emails = [(_uk(r["sent_at"]), r["firm_id"], r["mailbox"]) for r in db.all(
        "SELECT firm_id, sent_at, mailbox FROM messages WHERE channel='email' AND status='sent' AND kind!='apology'")]
    tests = [_uk(r["sent_at"]) for r in db.all("SELECT sent_at FROM placement_tests")]
    hours = Counter(t.hour for t, _ in forms)
    ehours = Counter(t.hour for t, _f, _m in emails)
    thours = Counter(t.hour for t in tests)
    print("\nhour   forms  emails  spam tests")
    for h in range(7, 18):
        print(f"{h:02d}:00  {hours[h]:>5}  {ehours[h]:>6}  {thours[h]:>10}")
    print(f"total  {len(forms):>5}  {len(emails):>6}  {len(tests):>10}   (first Inbox result {first_inbox:%H:%M}; "
          f"sales@ cap {max(caps_seen)}; "
          f"{runs} forms runs; {len(ids['captcha'])} CAPTCHA firms skipped; "
          f"{len(ids['used_not_reached'] & {f for _t, f in forms})} of Ray's never-reached 8-10 Dec firms got a first form)")

    form_firms = {f for _t, f in forms}
    email_firms = {f for _t, f, _m in emails}
    assert len(forms) <= cap and len(forms) == len(form_firms)            # cap, nobody twice
    assert len(forms) == cap or ran_out, (len(forms), cap)                 # filled the cap or used every firm
    assert {f for _t, f in submits} == form_firms
    assert len(emails) <= 50 and all(m == CFG["sales"] for _t, _f, m in emails)
    assert emails and len(emails) <= max(caps_seen), (len(emails), max(caps_seen))
    assert cap_before_test == 0, cap_before_test                          # sales@ shut until a test lands in Inbox
    generic = db.scalar("SELECT COUNT(*) FROM messages m JOIN contacts c ON c.id=m.contact_id WHERE m.channel='email' "
                        "AND m.status='sent' AND c.is_generic=1")
    assert generic <= int(50 * 0.34), generic                              # generic inboxes: a third at most
    assert len(emails) == 50, len(emails)                                  # enough named contacts to fill the cap
    assert first_inbox is not None and min(t for t, _f, _m in emails) >= first_inbox      # spam check first
    assert not form_firms & ids["rotation"], "a rotation firm was touched before 22 Dec"
    assert not (form_firms | email_firms) & (ids["ray_form"] | ids["ray_email"]), "a firm Ray emailed was touched"
    assert not form_firms & ids["captcha"], "a CAPTCHA form was submitted"
    assert form_firms <= set(ids["form"]) | ids["used_not_reached"]
    assert email_firms <= set(ids["email"])
    for t, *_ in emails:                                                    # email: Mon-Fri 08:00-17:30 only
        assert t.weekday() < 5 and "08:00" <= t.strftime("%H:%M") < "17:30", t
    for t, *_ in forms:                                                     # forms: inside the forms window
        assert t.weekday() in fwin["days"] and fwin["start"] <= t.strftime("%H:%M") < fwin["end"], t
    # ---- the rotation opens exactly 14 days after Ray's run: nothing on Mon 21 Dec, 8 Dec firms on Tue 22 Dec
    def forms_on(day, runs):
        n0 = len(submits)
        SIM["now"] = day.replace(hour=9)
        for _ in range(runs):
            submit_due_forms(ctx, 10, sleep=FakeTime.sleep)
            SIM["now"] += timedelta(seconds=60)
        return {f for _t, f in submits[n0:]}

    on_21 = forms_on(DAY + timedelta(days=6), 6)
    assert not on_21 & ids["rotation"], "rotation firm before 22 Dec"
    on_22 = forms_on(DAY + timedelta(days=7), 12)
    rot = on_22 & ids["rotation"]
    assert rot, "the 8 Dec firms did not rotate on 22 Dec"
    dates = {r["contacted_on"] for r in db.all(
        f"SELECT h.contacted_on FROM contact_history h JOIN firms f ON f.domain=h.domain "
        f"WHERE f.id IN ({','.join('?' * len(rot))})", tuple(rot))}
    assert dates == {"2026-12-08"}, dates
    print(f"Mon 21 Dec: {len(on_21)} forms, 0 rotation; Tue 22 Dec: {len(on_22)} forms, {len(rot)} rotation (all 8 Dec)")
