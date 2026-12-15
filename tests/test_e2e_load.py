"""Agent 8: load test. 300 fake firms through the real checker and the real forms lane logic (picking, send gate,
writer, message fitting, pacing, cap, bookkeeping) in fake time; only the browser itself is stubbed (each form
'takes' 20 s to load and fill and 6 s to submit on the fake clock). The forms job is driven the way main.py runs
it: every minute inside the 08:00-17:30 window, max 10 forms per run.

Checks: exactly the 250 cap on day 1 and the remaining 50 on day 2; every submit inside the window; at least
forms.min_seconds_between between two submits; no firm twice; each run returns (the lane never stalls)."""
from __future__ import annotations

import imaplib
import smtplib
import time as _real_time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import leadbot.forms
from leadbot.checker import apis, check_firm, gate
from leadbot.config import Mailbox
from leadbot.context import UK
from leadbot.http import PoliteFetcher
from tests.test_e2e_fortnight import CFG, REG, SIM, FakeIMAP, FakeSMTP, Mail, fetch_handler

N = 300
START = datetime(2026, 11, 30, 8, 0, tzinfo=UK)          # Monday


class FakeTime:
    """Stands in for the `time` module inside leadbot.forms.submit: the fake clock is SIM['now']."""

    @staticmethod
    def time() -> float:
        return SIM["now"].timestamp()

    @staticmethod
    def monotonic() -> float:
        return SIM["now"].timestamp()

    @staticmethod
    def sleep(sec: float) -> None:
        advance(sec)


def advance(sec: float) -> None:
    SIM["now"] = SIM["now"] + timedelta(seconds=sec)


class _Watchdog:
    fired = False

    def __init__(self, session, seconds):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Session:
    launches = 1

    def get(self):
        return object()


def stub_forms_lane(ctx, monkeypatch, captcha_ids: frozenset = frozenset()) -> list:
    """The real forms lane with only the browser stubbed, on the fake clock. Each form 'takes' 20 s to load and fill
    and 6 s to submit. Firms in captcha_ids show a CAPTCHA on the live page. Returns the list that collects
    (time, firm id) of every real submit."""
    from leadbot.forms import browser as B
    from leadbot.forms import submit as S
    roles = ["name", "company", "email", "phone", "message"]
    submits: list[tuple[datetime, int]] = []
    current = {"firm": None}

    def inspect_page(c, firm, page, deadline=None):
        advance(20)                                            # load the site, find the form, fill it
        current["firm"] = firm["id"]
        notes = {"has_form": True, "usable": True, "captcha": firm["id"] in captcha_ids, "tickbox": False,
                 "form_url": firm["form_url"], "no_solicitation": False, "resident_repair_form": False,
                 "careers": False}
        plan = [{"act": "fill", "role": r, "frame": 0, "i": k, "maxlen": None} for k, r in enumerate(roles)]
        return notes, {"frame": 0, "index": 0}, plan

    def submit(page, form, wait_s=20.0, state=None, fields=None, **kw):
        if state is not None:
            state["clicked"] = True
        submits.append((SIM["now"], current["firm"]))
        advance(6)
        return "sent", "confirmation shown", True

    @contextmanager
    def managed_session():
        yield _Session()

    monkeypatch.setattr(S, "time", FakeTime)
    monkeypatch.setattr(S, "inspect_page", inspect_page)
    monkeypatch.setattr(S, "_submit", submit)
    monkeypatch.setattr(S, "_fill", lambda *a, **kw: None)
    monkeypatch.setattr(S, "_shot", lambda c, page, firm, stage, **kw: f"/tmp/{firm['id']}-{stage}.png")
    monkeypatch.setattr(B, "new_page", lambda browser, timeout_ms=15_000: object())
    monkeypatch.setattr(B, "close_page", lambda page: None)
    monkeypatch.setattr(B, "dismiss_consent", lambda page: None)
    monkeypatch.setattr(B, "captcha_live", lambda page: [])
    monkeypatch.setattr(B, "Watchdog", _Watchdog)
    monkeypatch.setattr(B, "managed_session", managed_session)
    return submits


@pytest.fixture
def load(ctx, monkeypatch, tmp_path):
    REG.clear()
    for i in range(N):
        REG[f"load-{i:03d}.test"] = (f"Load{i:03d} Block Management Ltd", f"072{i:05d}", "E8 1AA", "plain")
    Mail.accounts = {}
    gate._conns.clear()
    SIM["now"] = START
    CFG["sales"] = str(ctx.limits.get("identity", "reply_to")).lower()
    ctx.now = lambda: SIM["now"]
    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(fetch_handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.dry_run = False
    s = CFG["sales"]
    ctx.settings.sales_mailbox = Mailbox(s, "smtp.test", 587, "imap.test", 993, s, "pw", "sales")
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(gate, "_imap_factory", FakeIMAP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(leadbot.forms, "inspect_form", lambda c, fid, **kw: None)   # checker: static crawl only

    ctx.load_submits = stub_forms_lane(ctx, monkeypatch)
    return ctx


def test_300_firms_cap_pacing_and_no_stall(load, monkeypatch):
    ctx, db = load, load.db
    from leadbot.finder.store import Store
    from leadbot.forms import submit as S
    from leadbot.forms.submit import done_today, forms_window, submit_due_forms

    t_wall = _real_time.monotonic()
    store = Store(ctx)
    ids = [store.add(name=name, website=f"http://{dom}", source="test", segment="core", postcode=pc)
           for dom, (name, _n, pc, _k) in REG.items()]
    assert all(ids) and len(ids) == N
    t_check = _real_time.monotonic()
    for fid in ids:
        check_firm(ctx, fid)
    check_secs = _real_time.monotonic() - t_check
    ready = db.scalar("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel='form'")
    assert ready == N, db.all("SELECT reject_reason, COUNT(*) n FROM firms GROUP BY 1")

    gap = float(ctx.limits.get("forms", "min_seconds_between"))
    cap = int(ctx.limits.get("forms", "start_per_day"))
    if cap >= N:                     # 500/day since 15 Dec: a smaller cap here so day 1 still stops at it
        cap = N * 2 // 3
        monkeypatch.setattr(S, "forms_cap_today", lambda c: cap)
    win = forms_window(ctx)                                   # forms' own window (24/7 since 15 Dec)
    days = {}
    for day in (1, 2):
        midnight = (START + timedelta(days=day - 1)).replace(hour=0, minute=0)
        SIM["now"] = midnight + timedelta(hours=int(win["start"][:2]), minutes=int(win["start"][3:]))
        end = midnight + timedelta(hours=int(win["end"][:2]), minutes=int(win["end"][3:]))
        calls = 0
        while SIM["now"] < end:
            before = SIM["now"]
            t0 = _real_time.monotonic()
            submit_due_forms(ctx, 10, sleep=FakeTime.sleep)       # the forms job, once a minute
            assert _real_time.monotonic() - t0 < 30, "one forms run took too long (stalled?)"
            calls += 1
            assert calls < 24 * 60 + 10, "the forms lane is spinning"
            if SIM["now"] - before < timedelta(seconds=60):
                SIM["now"] = before + timedelta(seconds=60)
        stamps = [t for t, _ in ctx.load_submits if t.date() == midnight.date()]
        SIM["now"] = min(SIM["now"], end - timedelta(seconds=1))     # done_today() for that day, not the next
        days[day] = {"sent": done_today(ctx), "calls": calls, "first": min(stamps), "last": max(stamps)}

    stamps = sorted(t for t, _ in ctx.load_submits)
    gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:]) if a.date() == b.date()]
    per_hour = days[1]["sent"] / ((days[1]["last"] - days[1]["first"]).total_seconds() / 3600)
    wall = _real_time.monotonic() - t_wall
    print(f"\nload: {N} firms checked in {check_secs:.1f}s; day 1 {days[1]['sent']} forms "
          f"{days[1]['first']:%H:%M}-{days[1]['last']:%H:%M} ({per_hour:.1f}/hour, {days[1]['calls']} runs); "
          f"day 2 {days[2]['sent']} forms {days[2]['first']:%H:%M}-{days[2]['last']:%H:%M}; "
          f"gap min {min(gaps):.0f}s avg {sum(gaps) / len(gaps):.0f}s; wall {wall:.0f}s")

    assert days[1]["sent"] == cap                                  # exactly the cap
    assert days[2]["sent"] == N - cap                              # the rest the next day
    assert min(gaps) >= gap                                        # never faster than the locked minimum
    for t in stamps:                                               # inside the forms window
        assert win["start"] <= t.strftime("%H:%M") < win["end"] and t.weekday() in win["days"]
    assert days[1]["last"].strftime("%H:%M") < win["end"]
    per_firm = db.all("SELECT firm_id, COUNT(*) n FROM messages WHERE channel='form' AND status='sent' GROUP BY 1")
    assert len(per_firm) == N and all(r["n"] == 1 for r in per_firm)          # nobody twice
    sent_days = {r["d"] for r in db.all("SELECT DISTINCT date(sent_at) d FROM messages WHERE status='sent'")}
    assert len(sent_days) == 2
    assert not db.scalar("SELECT COUNT(*) FROM messages WHERE status='sending'")
    assert datetime.now(timezone.utc).year >= 2026                 # (sanity: real clock untouched by the fake)
