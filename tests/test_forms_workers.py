"""Two forms workers side by side (forms.workers): no firm is ever done twice, every worker keeps the locked
min_seconds_between gap itself, and the daily cap stays exact - with real threads, real SQLite, browser stubbed."""
import threading
import time
from contextlib import contextmanager

import pytest

import leadbot.checker
import leadbot.outreach_mail
from leadbot import main as M
from leadbot.forms import browser as B
from leadbot.forms import captcha as CAP
from leadbot.forms import submit as S

GAP = 0.3                      # seconds between one worker's submissions in these tests (live: 45)


class _Limits:
    """ctx.limits with a few forms values swapped (the real file stays the locked one)."""

    def __init__(self, base, **forms):
        self._base, self._forms = base, forms

    def get(self, *keys, default=None):
        if len(keys) == 2 and keys[0] == "forms" and keys[1] in self._forms:
            return self._forms[keys[1]]
        return self._base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self._base, name)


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


@pytest.fixture
def wctx(ctx, monkeypatch):
    """Live mode, 24/7 forms window, 2 workers, a short gap; browser, gate and writer stood in for."""
    ctx.settings.dry_run = False
    ctx.limits = _Limits(ctx.limits, min_seconds_between=GAP, workers=2,
                         window={"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "24:00",
                                 "skip_bank_holidays": False})
    submits, lock = [], threading.Lock()
    tls = threading.local()

    def send_gate(c, firm_id, channel, kind="first"):
        n = c.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND channel='form' "
                        "AND status IN ('sent','sending')", (firm_id,), 0)
        return (n == 0, "already sent" if n else "ok")

    def write_message(c, firm_id, kind="first", channel="email"):
        return c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (firm_id, channel, kind, "Hello from ConstFix", "drafted"))

    def inspect_page(c, firm, page, deadline=None):
        time.sleep(0.002 * (firm["id"] % 5))               # sites take different times to load
        tls.firm = firm["id"]
        notes = {"has_form": True, "usable": True, "captcha": False, "tickbox": False,
                 "form_url": firm["form_url"], "no_solicitation": False, "resident_repair_form": False,
                 "careers": False}
        plan = [{"act": "fill", "role": r, "frame": 0, "i": k, "maxlen": None}
                for k, r in enumerate(["name", "company", "email", "phone", "message"])]
        return notes, {"frame": 0, "index": 0}, plan

    def submit(page, form, wait_s=20.0, state=None, fields=None, **kw):
        if state is not None:
            state["clicked"] = True
        with lock:
            submits.append((threading.current_thread().name, tls.firm, time.time()))
        return "sent", "confirmation shown", True

    @contextmanager
    def managed_session():
        yield _Session()

    monkeypatch.setattr(leadbot.checker, "send_gate", send_gate, raising=False)
    monkeypatch.setattr(leadbot.outreach_mail, "write_message", write_message, raising=False)
    monkeypatch.setattr(S, "inspect_page", inspect_page)
    monkeypatch.setattr(S, "store_notes", lambda c, fid, notes: None)
    monkeypatch.setattr(S, "check_form_message", lambda body: type("R", (), {"ok": True, "problems": []})())
    monkeypatch.setattr(S, "_submit", submit)
    monkeypatch.setattr(S, "_fill", lambda *a, **kw: None)
    monkeypatch.setattr(S, "_shot", lambda c, page, firm, stage, **kw: f"/tmp/{firm['id']}-{stage}.png")
    monkeypatch.setattr(CAP, "live_signals", lambda page, form: [])
    monkeypatch.setattr(B, "new_page", lambda browser, timeout_ms=15_000: object())
    monkeypatch.setattr(B, "close_page", lambda page: None)
    monkeypatch.setattr(B, "dismiss_consent", lambda page: None)
    monkeypatch.setattr(B, "click_next", lambda *a, **kw: False)
    monkeypatch.setattr(B, "Watchdog", _Watchdog)
    monkeypatch.setattr(B, "managed_session", managed_session)
    ctx.worker_submits = submits
    return ctx


def add_firms(ctx, n):
    for i in range(n):
        ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate, "
                      "form_notes, score) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (f"Worker Test {i:03d} Ltd", f"wtest{i:03d}.co.uk", f"https://wtest{i:03d}.co.uk", "test",
                       "verified", "form", f"https://wtest{i:03d}.co.uk/contact", 1,
                       '{"has_form": true, "captcha": false}', 100 - i))


def run_workers(ctx, workers=2, rounds=4):
    """Each worker = the forms lane's job, once a 'minute' (here: back to back), in its own thread."""
    errors = []

    def lane(w):
        try:
            for _ in range(rounds):
                M.job_forms(ctx, worker=w)
        except Exception as e:                                  # pragma: no cover - shown in the assert
            errors.append(repr(e))

    threads = [threading.Thread(target=lane, args=(w,), name=f"worker{w}") for w in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert not errors and not any(t.is_alive() for t in threads), errors


def test_two_workers_never_double_send_keep_their_gap_and_the_cap(wctx, monkeypatch):
    cap = 14
    monkeypatch.setattr(S, "forms_cap_today", lambda c: cap)
    add_firms(wctx, 40)
    run_workers(wctx)
    subs = wctx.worker_submits
    firms = [f for _w, f, _t in subs]
    assert len(firms) == len(set(firms)), "a firm got two forms"
    assert len(subs) == cap and S.done_today(wctx) == cap                     # exactly the cap, not one more
    by_worker = {}
    for w, _f, t in subs:
        by_worker.setdefault(w, []).append(t)
    assert set(by_worker) == {"worker0", "worker1"}, by_worker                 # both browsers did forms
    for w, ts in by_worker.items():                                            # each keeps the locked gap itself
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        assert all(g >= GAP * 0.98 for g in gaps), (w, gaps)
    db = wctx.db
    per_firm = db.all("SELECT firm_id, COUNT(*) n FROM messages WHERE channel='form' AND status IN ('sent','sending') "
                      "GROUP BY firm_id HAVING n > 1")
    assert per_firm == []
    assert not db.scalar("SELECT COUNT(*) FROM messages WHERE status='sending'")
    runs = [r for r in db.all("SELECT data FROM events WHERE type='forms_run'")]
    import json
    assert {json.loads(r["data"])["worker"] for r in runs} == {0, 1}
    assert db.kv_get(S.pace_key(0)) and db.kv_get(S.pace_key(1))               # one pacing clock per worker


def test_workers_share_the_firms_until_none_is_left(wctx, monkeypatch):
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    add_firms(wctx, 9)
    run_workers(wctx, rounds=3)
    firms = [f for _w, f, _t in wctx.worker_submits]
    assert sorted(firms) == sorted(set(firms)) and len(firms) == 9              # every firm once, nobody twice
    assert S.pick_firms(wctx, 5) == []                                         # nothing left to pick today


def test_claim_is_atomic_across_threads(wctx):
    add_firms(wctx, 1)
    fid = wctx.db.scalar("SELECT id FROM firms")
    wins, barrier = [], threading.Barrier(8)

    def grab():
        barrier.wait()
        if S.claim_firm(wctx, fid):
            wins.append(threading.current_thread().name)

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(wins) == 1
    assert not S.claim_firm(wctx, fid)                                         # the same day: still taken
    wctx.db.kv_set(f"form_try:{fid}", "2026-12-14")                            # tried yesterday: free again today
    assert S.claim_firm(wctx, fid)


def test_cap_reservation_is_exact_across_threads(wctx, monkeypatch):
    cap = 5
    monkeypatch.setattr(S, "forms_cap_today", lambda c: cap)
    add_firms(wctx, 12)
    mids = [wctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (r["id"], "form", "first", "x", "drafted")) for r in wctx.db.all("SELECT id FROM firms")]
    ok, barrier = [], threading.Barrier(len(mids))

    def reserve(mid):
        barrier.wait()
        if S._reserve_send(wctx, mid):
            ok.append(mid)

    threads = [threading.Thread(target=reserve, args=(m,)) for m in mids]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(ok) == cap
    assert wctx.db.scalar("SELECT COUNT(*) FROM messages WHERE status='sending'") == cap


def test_cap_filled_by_another_worker_means_no_click(wctx, monkeypatch):
    """Worker A started its run with room; worker B filled the cap meanwhile: A stops before the click."""
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 3)
    add_firms(wctx, 2)
    other = wctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('Other Ltd','other.co.uk','t','dnc')")
    real_inspect = S.inspect_page

    def inspect_then_other_worker_fills_cap(c, firm, page, deadline=None):
        for _ in range(3):
            c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                        (other, "form", "first", "x", "sent", S._utc(c)))
        return real_inspect(c, firm, page, deadline)

    monkeypatch.setattr(S, "inspect_page", inspect_then_other_worker_fills_cap)
    out = S.submit_due_forms(wctx, 1, worker=1, sleep=lambda s: None)
    assert out["sent"] == 0 and out["skipped"] == 2 and wctx.worker_submits == []          # no click at all
    evs = wctx.db.all("SELECT data FROM events WHERE type='form_skipped'")
    assert len(evs) == 2 and all("daily forms cap reached" in e["data"] for e in evs)
    assert {r["status"] for r in wctx.db.all("SELECT status FROM messages WHERE firm_id != ?", (other,))} == \
        {"blocked"}


def test_workers_setting_adds_lanes(wctx):
    """SPEED1 (16 Dec): a lane for every possible worker (2..8) exists from the start; one above forms.workers (Ray's
    Settings 'Forms side by side') is idle - its job is not due - so a change applies within a minute."""
    assert S.forms_workers(wctx) == 2
    assert M.forms_worker_lanes(wctx) == [f"forms{i}" for i in range(2, S.MAX_WORKERS + 1)]
    js = {j.name: j for j in M.jobs(wctx)}
    assert js["forms"].lane == "forms" and js["forms_2"].lane == "forms2" and js["forms_8"].lane == "forms8"
    assert js["forms_2"].every == js["forms"].every
    assert js["forms_2"].when(wctx) and not js["forms_3"].when(wctx)          # 2 side by side: worker 3 idle
    assert "forms_2" not in {j.name for j in M.jobs()}                         # no ctx: the plain list
    wctx.limits = _Limits(wctx.limits, workers=1)
    assert not js["forms_2"].when(wctx)
    wctx.limits = _Limits(wctx.limits, workers=5)
    assert js["forms_5"].when(wctx) and not js["forms_6"].when(wctx)
    wctx.limits = _Limits(wctx.limits, workers=99)
    assert S.forms_workers(wctx) == S.MAX_WORKERS == 8                         # never more than 8 browsers
    assert js["forms_8"].when(wctx)


def test_live_config_workers(ctx):
    assert S.forms_workers(ctx) == int(ctx.limits.get("forms", "workers")) >= 2
    assert len(M.forms_worker_lanes(ctx)) == S.MAX_WORKERS - 1


def test_live_captcha_claim_keeps_the_forms_lane_off(wctx):
    """A firm Ray has open in the Edge helper / phone (live assist claim) is never claimed by a forms worker."""
    from leadbot.assist import core as A
    add_firms(wctx, 1)
    fid = wctx.db.scalar("SELECT id FROM firms")
    assert A.claim(wctx, fid, "ext:dev1", "xjob1")
    assert S.claim_firm(wctx, fid) is False
    assert wctx.db.kv_get(f"{S._attempt_key(wctx)}{fid}") is None          # the forms lane didn't even mark it
    A.release(wctx, fid, "xjob1")
    assert S.claim_firm(wctx, fid) is True


def test_forms_claim_keeps_the_edge_helper_off_today(wctx):
    """Once a forms worker has claimed a firm today, the Edge API's claim_firm check refuses it (same key)."""
    add_firms(wctx, 1)
    fid = wctx.db.scalar("SELECT id FROM firms")
    assert S.claim_firm(wctx, fid) is True
    assert S.claim_firm(wctx, fid) is False                                # what ext.next() now calls first


def test_cap_reservation_ignores_captcha_helper_sends(wctx, monkeypatch):
    """Ray's CAPTCHA forms (variant 'assist') have their own cap: they never use up the bot's forms cap."""
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 2)
    add_firms(wctx, 3)
    ids = [r["id"] for r in wctx.db.all("SELECT id FROM firms ORDER BY id")]
    for _ in range(5):
        wctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, variant) "
                       "VALUES (?,?,?,?,?,?,?)", (ids[0], "form", "first", "x", "sent", S._utc(wctx), "assist"))
    mids = [wctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (f, "form", "first", "x", "drafted")) for f in ids]
    got = [S._reserve_send(wctx, m) for m in mids]
    assert got == [True, True, False]                                     # 2 = the bot's cap, assist rows ignored
    assert S.done_today(wctx) == 2
