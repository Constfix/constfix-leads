"""IMP4 (Ray 16 Dec 03:12-03:14): big block managers (20+ blocks) get a professional email instead of forms, from
sales@ 08:00-12:00 on weekdays, 80/day ramping by 10 after 2 healthy days to 200; health guards unchanged."""
import datetime as dt

import pytest

from leadbot.checker import big_managers as bm
from leadbot.checker import send_gate
from leadbot.facts import SIGNATURE, check_text
from leadbot.outreach_mail import caps, common
from leadbot.outreach_mail import writer as w

pytestmark = pytest.mark.email_live
UK = common.UK


def _agents(ctx, firm_id, blocks, name="Quillbrook Block Management Ltd", how="company number (check)"):
    """The agent row, linked as the checker's strict matcher links it (lead 16 Dec: only a STRICT link routes a firm
    or raises its priority; how='name_only' is a hint only - tests/test_strict_routing.py)."""
    from leadbot.finder.agents import ensure_table, akey
    ensure_table(ctx)
    ctx.db.execute("INSERT OR REPLACE INTO ch_agents(key, label, blocks, state, firm_id, link_how) VALUES (?,?,?,?,?,?)",
                   (akey(name.upper()), name.upper(), blocks, "done", firm_id, how if firm_id else None))


def _firm(ctx, name="Quillbrook Block Management Ltd", domain="quillbrookblocks.test", channel="form",
          status="verified", big=None):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, "
        "form_url, score, big_blocks) VALUES (?,?,?,'test',?, 'core', 'block / estate manager', ?, 1, ?, 0.8, ?)",
        (name, domain, f"https://{domain}/", status, channel, f"https://{domain}/contact", big))
    return fid


def _contact(ctx, fid, email):
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, verify_status, source_url, source_kind, "
                  "published_on_own_site, mx_ok) VALUES (?,?,?,?,?,?,?,?)",
                  (fid, email, 1, None, "https://quillbrookblocks.test/contact", "own_site", 1, 1))


# ---------------------------------------------------------------- routing
def test_block_count_takes_the_larger_of_companies_house_and_the_site(ctx):
    fid = _firm(ctx)
    _agents(ctx, fid, 121)
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert bm.block_count(ctx.db, f, "We manage 40 blocks across north London.") == (
        121, "121 block companies registered care of it at Companies House")
    assert bm.block_count(ctx.db, {"id": None, "name": "Small Lets"}, "We manage 35 blocks in Kent.")[0] == 35
    assert bm.block_count(ctx.db, {"id": None, "name": "Small Lets"}, "We manage 900 homes.")[0] == 0   # homes != blocks


def test_route_twenty_blocks_goes_to_email_nineteen_stays_on_forms(ctx):
    fid = _firm(ctx)
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    own = [{"email": "info@quillbrookblocks.test"}]
    assert bm.route(ctx, f, "We manage 20 blocks", "form", own, "quillbrookblocks.test")[0] == "email"
    assert bm.route(ctx, f, "We manage 19 blocks", "form", own, "quillbrookblocks.test")[0] == "form"
    # no address on its own domain: stays a form lead
    assert bm.route(ctx, f, "We manage 60 blocks", "form", [{"email": "x@gmail.com"}], "quillbrookblocks.test")[0] == "form"
    assert bm.min_blocks(ctx) == 20


def test_sweep_moves_queued_big_managers_with_an_own_domain_address(ctx, monkeypatch):
    big, small, noaddr = _firm(ctx), _firm(ctx, "Tiny Lets Ltd", "tinylets.test"), \
        _firm(ctx, "Axeford Block Management Ltd", "axefordblocks.test")
    _agents(ctx, big, 121)
    _agents(ctx, small, 19, "Tiny Lets Ltd")
    _agents(ctx, noaddr, 78, "Axeford Block Management Ltd")
    _contact(ctx, big, "info@quillbrookblocks.test")
    _contact(ctx, small, "info@tinylets.test")
    monkeypatch.setattr("leadbot.checker.contact_sendable", lambda c, x: True)
    res = bm.sweep(ctx)
    assert res == {"looked": 2, "moved": 1, "no_address": 1}
    ch = {r["id"]: (r["channel"], r["big_blocks"]) for r in ctx.db.all("SELECT id, channel, big_blocks FROM firms")}
    assert ch[big] == ("email", 121) and ch[small] == ("form", None) and ch[noaddr] == ("form", 78)
    assert bm.lane_count(ctx.db) == 1


# ---------------------------------------------------------------- the gate: no more forms; first email after 14 days
def _form_sent(ctx, fid, day):
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, body, sent_at, created_at) VALUES "
                   "(?, 'form', 'first', 'sent', 'x', ?, ?)", (fid, f"{day} 10:00:00", f"{day} 10:00:00"))


def test_gate_waits_fourteen_days_after_a_form_then_allows_the_email_and_stops_rotation(ctx, monkeypatch):
    fid = _firm(ctx, channel="email", status="contacted", big=121)
    _contact(ctx, fid, "info@quillbrookblocks.test")
    _form_sent(ctx, fid, "2026-12-10")
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 16, 9, 0), raising=False)
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and "14-day form gap" in why
    ok, why = send_gate(ctx, fid, "form", "rotation")
    assert not ok and "moved to the email lane" in why
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 24, 9, 0), raising=False)
    ok, why = send_gate(ctx, fid, "email", "first")
    assert ok, why


def test_gate_still_one_first_email_only_for_big_managers(ctx, monkeypatch):
    fid = _firm(ctx, channel="email", status="contacted", big=121)
    _contact(ctx, fid, "info@quillbrookblocks.test")
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, body, sent_at, created_at) VALUES "
                   "(?, 'email', 'first', 'sent', 'x', '2026-12-01 09:00:00', '2026-12-01 09:00:00')", (fid,))
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 20, 9, 0), raising=False)
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok


def test_small_firm_keeps_the_old_rules(ctx, monkeypatch):
    fid = _firm(ctx, channel="email", status="contacted", big=5)
    _contact(ctx, fid, "info@quillbrookblocks.test")
    _form_sent(ctx, fid, "2026-12-01")
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 20, 9, 0), raising=False)
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok


# ---------------------------------------------------------------- wording
def test_big_manager_email_wording_signature_no_links_no_price(ctx):
    for label, (p1, p2) in w.BIG_MANAGER_VARIANTS.items():
        body = w._fit(None, p1, p2, "email")
        assert body.startswith("Hello,\n\nI'm Ray, Manager at ConstFix Ltd, a London repairs and maintenance contractor")
        assert body.rstrip().endswith(SIGNATURE)
        assert "http" not in body and "www." not in body and "£" not in body and "120" not in body
        assert w.words_before_signoff(body) <= 120
        for subj in w.BIG_MANAGER_SUBJECTS.values():
            r = check_text(body, subj)
            assert r.ok, (label, subj, r.problems)


def test_writer_uses_the_big_manager_email_and_balances_subjects(ctx, monkeypatch):
    fid = _firm(ctx, channel="email", big=121)
    _contact(ctx, fid, "info@quillbrookblocks.test")
    seen = set()
    for _ in range(2):
        mid = w.write_message(ctx, fid, "first", "email")
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
        assert m["status"] == "drafted", m["blocked_reason"]
        assert m["body_variant"] == "email-big-1" and m["subject"] in w.BIG_MANAGER_SUBJECTS.values()
        seen.add(m["variant"])
    assert seen == {"bm-A", "bm-B"}


# ---------------------------------------------------------------- volume, ramp and window
def test_live_limits_window_and_volume(ctx):
    assert common.window(ctx) == ([0, 1, 2, 3, 4], 8 * 60, 12 * 60)
    sm = ctx.limits.get("email", "sales_mailbox")
    assert sm["per_weekday"][0] == 80 and sm["per_weekday"][5] == 0 and sm["ramp_step"] == 10
    assert sm["max_per_day"] == 200 and sm["healthy_days_before_raise"] == 2
    assert ctx.limits.get("email", "total_daily_cap") >= 200
    assert ctx.limits.get("send_window", "end") == "17:30"        # Ray's pulse / reminders keep the long window


def test_window_edges_and_next_day(ctx):
    at = lambda h, m, d=16: dt.datetime(2026, 12, d, h, m, tzinfo=UK)     # 16 Dec 2026 is a Wednesday
    assert not common.in_window(ctx, at(7, 59)) and common.in_window(ctx, at(8, 0))
    assert common.in_window(ctx, at(11, 59)) and not common.in_window(ctx, at(12, 0))
    assert not common.in_window(ctx, at(12, 1))
    assert common.in_window(ctx, at(8, 0, 17))                                  # next day starts again at 08:00
    assert not common.in_window(ctx, at(9, 0, 19))                              # Saturday


def test_quota_spread_evenly_over_the_four_hours(ctx, monkeypatch):
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 16, 10, 0), raising=False)
    assert common.due_by_now(ctx, 80) == 40                                       # half-way through 08:00-12:00
    gap = common.email_gap_seconds(ctx, "sales@constfix.co.uk", 80)
    assert 60 <= gap <= 180 * 1.3 + 1                                             # 120 min left / 40 left ~ 3 min


def _mailbox(ctx, **kw):
    r = caps.mailbox_row(ctx, "sales@constfix.co.uk", "sales")
    r.update(kw)
    return r


def test_sales_ramp_ten_after_two_healthy_days_capped_at_200(ctx):
    day = dt.date(2026, 12, 16)
    healthy = {"sent": 80, "bounces": 0, "complaints": 0, "spam_blocks": 0, "blocklisted": 0}
    r = _mailbox(ctx, daily_cap=0, healthy_streak=0, state="active")
    r = caps.advance(ctx, r, healthy, day)
    assert int(r["daily_cap"] or 0) == 0                                          # 1 healthy day: no raise yet
    r = caps.advance(ctx, r, healthy, day)
    assert int(r["daily_cap"]) == 10                                              # 2 healthy days: +10 (90/day)
    for _ in range(40):
        r = caps.advance(ctx, r, healthy, day)
    assert int(r["daily_cap"]) == 200 - 80                                       # never above 200 a day


def test_health_guards_still_stop_and_halve(ctx):
    day = dt.date(2026, 12, 16)
    r = _mailbox(ctx, daily_cap=40, healthy_streak=1, state="active")
    r = caps.advance(ctx, r, {"sent": 80, "bounces": 2, "complaints": 0, "spam_blocks": 0, "blocklisted": 0}, day)
    assert r["state"] == "halved"
    caps.stop(ctx, "sales@constfix.co.uk", "complaint")
    assert caps.mailbox_row(ctx, "sales@constfix.co.uk")["state"] == "stopped"


def test_sender_picks_big_managers_first_after_the_form_gap(ctx, monkeypatch):
    from leadbot.outreach_mail import sender
    due = _firm(ctx, channel="email", status="contacted", big=121)
    wait = _firm(ctx, "Axeford Block Management Ltd", "axefordblocks.test", channel="email", status="contacted", big=78)
    _form_sent(ctx, due, "2026-12-01")
    _form_sent(ctx, wait, "2026-12-12")
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 16, 9, 0), raising=False)
    picked = sender.candidates(ctx, 10)
    assert (due, "first") in picked and all(fid != wait for fid, _ in picked)


# ---------------------------------------------------------------- Fixflo / Dwellant users (Ray 16 Dec 03:34)
def _portal(ctx, fid, portal="fixflo"):
    from leadbot.portal_hosts import tag
    tag(ctx.db, fid, portal, f"https://quillbrook.{portal}.com/", "ct")


def _letting_agent(ctx, name="Harlow Lettings Ltd", domain="harlowlets.test", channel="form", status="verified"):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, "
        "form_url, score) VALUES (?,?,?,'test',?, 'core', 'letting agent that manages property', ?, 1, ?, 0.8)",
        (name, domain, f"https://{domain}/", status, channel, f"https://{domain}/contact"))


def _row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_fixflo_letting_agent_goes_to_email_and_is_asked_about_properties(ctx):
    fid = _letting_agent(ctx)
    _portal(ctx, fid)
    own = [{"email": "office@harlowlets.test"}]
    ch, n, why = bm.route(ctx, _row(ctx, fid), "Lettings and property management in Harlow.", "form", own,
                          "harlowlets.test")
    assert ch == "email" and n == 0 and "Fixflo" in why
    ctx.db.execute("UPDATE firms SET channel='email' WHERE id=?", (fid,))
    _contact(ctx, fid, "office@harlowlets.test")
    assert bm.lane(ctx, _row(ctx, fid)) == "fixflo" and not bm.manages_blocks(ctx, _row(ctx, fid))
    seen = set()
    for _ in range(2):
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "email"),))
        assert m["status"] == "drafted", m["blocked_reason"]
        assert "for the properties you manage?" in m["body"] and "blocks" not in m["body"] + m["subject"]
        assert m["body_variant"] == "email-big-1p" and m["body"].rstrip().endswith(SIGNATURE)
        assert check_text(m["body"], m["subject"]).ok and w.words_before_signoff(m["body"]) <= 120
        seen.add((m["variant"], m["subject"]))
    assert seen == {("bm-Ap", "Repairs contractor for your properties"),
                    ("bm-B", "Approved contractor enquiry – ConstFix Ltd")}
    assert "email-big-1p" in w.EMAIL_VARIANT_NAMES


def test_fixflo_block_manager_goes_to_email_and_is_asked_about_blocks(ctx):
    fid = _firm(ctx)                                               # firm type 'block / estate manager', 0 blocks known
    _portal(ctx, fid)
    own = [{"email": "info@quillbrookblocks.test"}]
    assert bm.route(ctx, _row(ctx, fid), "", "form", own, "quillbrookblocks.test")[0] == "email"
    ctx.db.execute("UPDATE firms SET channel='email' WHERE id=?", (fid,))
    _contact(ctx, fid, "info@quillbrookblocks.test")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "email"),))
    assert m["status"] == "drafted", m["blocked_reason"]
    assert "for the blocks you manage?" in m["body"] and m["body_variant"] == "email-big-1"
    # a letting agent with 3+ block companies care of it at Companies House counts as a block manager too
    la = _letting_agent(ctx, "Brookfield Lettings Ltd", "brookfieldlets.test")
    assert not bm.manages_blocks(ctx, _row(ctx, la))
    _agents(ctx, la, 3, "Brookfield Lettings Ltd")
    assert bm.manages_blocks(ctx, _row(ctx, la))


def test_untagged_small_firm_stays_on_forms_and_dwellant_counts_too(ctx):
    fid = _letting_agent(ctx)
    own = [{"email": "office@harlowlets.test"}]
    assert bm.route(ctx, _row(ctx, fid), "We manage 4 blocks.", "form", own, "harlowlets.test")[0] == "form"
    assert bm.lane(ctx, _row(ctx, fid)) is None
    _portal(ctx, fid, "dwellant")
    assert bm.route(ctx, _row(ctx, fid), "", "form", own, "harlowlets.test")[0] == "email"
    # no address on its own domain: still a form lead
    assert bm.route(ctx, _row(ctx, fid), "", "form", [{"email": "x@gmail.com"}], "harlowlets.test")[0] == "form"


def test_portal_lane_can_be_switched_off(ctx, monkeypatch):
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: [] if k == ("email", "portal_users_to_email")
                        else real(self, *k, default=default))
    fid = _letting_agent(ctx)
    _portal(ctx, fid)
    assert bm.route(ctx, _row(ctx, fid), "", "form", [{"email": "office@harlowlets.test"}], "harlowlets.test")[0] == "form"


def test_sweep_moves_fixflo_users_once_and_gate_keeps_the_form_gap(ctx, monkeypatch):
    moved, noaddr = _letting_agent(ctx), _letting_agent(ctx, "Brookfield Lettings Ltd", "brookfieldlets.test")
    plain = _letting_agent(ctx, "Kestrel Lettings Ltd", "kestrellets.test")
    for fid in (moved, noaddr):
        _portal(ctx, fid)
    _contact(ctx, moved, "office@harlowlets.test")
    _contact(ctx, plain, "office@kestrellets.test")
    monkeypatch.setattr("leadbot.checker.contact_sendable", lambda c, x: True)
    assert bm.sweep(ctx) == {"looked": 2, "moved": 1, "no_address": 1, "portal_moved": 1}
    assert [_row(ctx, f)["channel"] for f in (moved, noaddr, plain)] == ["email", "form", "form"]
    assert bm.sweep(ctx)["looked"] == 0                       # the one without an address isn't re-read every run
    assert bm.portal_lane_count(ctx.db) == 1 and bm.lane_count(ctx.db) == 0
    # the gate: 14 days after the last form, then the email; no more rotation forms
    ctx.db.execute("UPDATE firms SET status='contacted' WHERE id=?", (moved,))
    _form_sent(ctx, moved, "2026-12-10")
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 16, 9, 0), raising=False)
    ok, why = send_gate(ctx, moved, "email", "first")
    assert not ok and why.startswith("Fixflo user:") and "14-day form gap" in why
    ok, why = send_gate(ctx, moved, "form", "rotation")
    assert not ok and "moved to the email lane" in why
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(2026, 12, 24, 9, 0), raising=False)
    ok, why = send_gate(ctx, moved, "email", "first")
    assert ok, why
    from leadbot.outreach_mail import sender
    assert (moved, "first") in sender.candidates(ctx, 10)


def test_dashboard_counts_both_email_lane_groups(ctx):
    from leadbot.webapp import data, live
    from tests.test_webapp import limits
    big = _firm(ctx, channel="email", big=121)
    _portal(ctx, big)                                              # a big manager on Fixflo is counted once
    fx = _letting_agent(ctx, channel="email")
    _portal(ctx, fx)
    _portal(ctx, _letting_agent(ctx, "Kestrel Lettings Ltd", "kestrellets.test"))        # still on forms
    c = live.counters(data.connect_ro(ctx.settings.db_path), limits(ctx), dt.datetime(2026, 12, 16, 10, 0, tzinfo=UK),
                      False)
    assert (c["big_managers_email"], c["portal_users_email"]) == (1, 1)
