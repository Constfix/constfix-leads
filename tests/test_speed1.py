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


# ---------------------------------------------------------------- 2. no wait of our own between one worker's forms
from tests.test_forms_workers import _Limits, add_firms, wctx  # noqa: E402,F401  (stubbed browser, real threads)

WIN = {"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "24:00", "skip_bank_holidays": False}


def test_live_config_has_no_gap_between_one_workers_forms(wctx, monkeypatch):
    """forms.min_seconds_between is 0 live: a worker goes straight to its next firm (always another website) -
    15-16 Dec it waited 45 s + up to 40% between forms, 61% of the lane's time."""
    wctx.limits = _Limits(wctx.limits._base, window=WIN)              # the real file's gap, not the test's 0.3 s
    assert S.pace_gap(wctx) == 0
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    add_firms(wctx, 4)
    slept = []
    out = S.submit_due_forms(wctx, 10, worker=0, sleep=slept.append)
    assert out["sent"] == 4 and slept == []                            # four forms, not one second of waiting
    run = json.loads(wctx.db.one("SELECT data FROM events WHERE type='forms_run'")["data"])
    assert run["pacing_secs"] == 0


def test_a_gap_is_still_kept_when_set_and_jitter_is_drawn_once_per_firm(wctx, monkeypatch):
    """A gap > 0 (if ever set again) is kept from the last submission, and its jitter is drawn ONCE per firm: the
    second look right before Send used to draw a fresh one and could wait again."""
    wctx.limits = _Limits(wctx.limits, min_seconds_between=0.4)
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    draws = []
    real_uniform = S.random.uniform
    monkeypatch.setattr(S.random, "uniform", lambda a, b: draws.append((a, b)) or real_uniform(a, b))
    add_firms(wctx, 3)
    S.submit_due_forms(wctx, 10, worker=0)
    ts = [t for _w, _f, t in wctx.worker_submits]
    assert len(ts) == 3 and all(b - a >= 0.4 * 0.98 for a, b in zip(ts, ts[1:]))      # the gap still holds
    assert len(draws) == 3                                             # one draw per firm (was two)


# ---------------------------------------------------------------- forecasts follow the workers and the real time
def _run_event(ctx, secs, paced, clicks, held=0.0):
    ctx.db.log_event("forms_run", source="forms", data={"secs": secs, "pacing_secs": paced, "held_secs": held,
                                                        "sent": clicks, "sent_unconfirmed": 0, "failed": 0})


def test_lane_pace_uses_measured_seconds_per_form_and_the_worker_count(ctx):
    from leadbot import supply as SUP
    from leadbot.finder import pipeline
    workers = S.forms_workers(ctx)
    assert S.pace_gap(ctx) == 0
    assert SUP.form_secs(ctx) == SUP.FILL_S                            # no runs yet: 25 s a form
    assert SUP.lane_pace(ctx) == round(workers * 3600 / 25, 1)         # was: a 150 s gap assumed for a 0 gap
    for _ in range(4):                                                 # 40 clicks, 1,000 s run, 200 s of it pacing
        _run_event(ctx, 250, 50, 10)
    assert SUP.form_secs(ctx) == 20.0
    assert SUP.lane_pace(ctx) == round(workers * 3600 / 20, 1)
    assert pipeline.forms_per_hour(ctx)[0] == SUP.lane_pace(ctx)       # the finder's figure is the same one


# ---------------------------------------------------------------- 3. more workers, adjustable, never two on one site
import threading  # noqa: E402
import time  # noqa: E402

from leadbot import appsettings  # noqa: E402
from leadbot import main as M  # noqa: E402


def test_forms_workers_is_a_setting_ray_can_change(ctx):
    s = appsettings.REGISTRY["forms_workers"]
    assert s.paths == (("forms", "workers"),) and (s.lo, s.hi) == (1, S.MAX_WORKERS) and s.group == "Forms"
    raw = {"forms": {"workers": 2}}
    appsettings.apply(raw, [("forms_workers", 6)])
    assert raw["forms"]["workers"] == 6
    for bad in (0, 9):
        with pytest.raises(appsettings.SettingError):
            appsettings.validate(s, bad)
    from leadbot.tools import forms_rate
    assert forms_rate.MAX_WORKERS == S.MAX_WORKERS


def test_two_workers_are_never_on_the_same_website_at_once(wctx, monkeypatch):
    """Two firms on one website (same host): while one worker is on it, the other leaves it for later."""
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    for i, dom in enumerate(["shared-site.co.uk", "www.shared-site.co.uk", "other-a.co.uk", "other-b.co.uk"]):
        wctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate, "
                       "form_notes, score) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (f"Site Test {i} Ltd", dom, f"https://{dom}", "test", "verified", "form",
                        f"https://{dom}/contact", 1, '{"has_form": true}', 100 - i))
    on, overlaps, lock = {}, [], threading.Lock()
    real_inspect = S.inspect_page

    def slow_inspect(c, firm, page, deadline=None):
        host = firm["domain"].removeprefix("www.")
        with lock:
            if on.get(host):
                overlaps.append(host)
            on[host] = on.get(host, 0) + 1
        time.sleep(0.4)                                                  # the site takes a while to load
        with lock:
            on[host] -= 1
        return real_inspect(c, firm, page, deadline)

    monkeypatch.setattr(S, "inspect_page", slow_inspect)
    threads = [threading.Thread(target=lambda w=w: [M.job_forms(wctx, worker=w) for _ in range(3)]) for w in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert overlaps == []                                                # never two workers on one site at once
    assert S.site_of({"domain": "WWW.Shared-Site.co.uk"}) == "shared-site.co.uk"
    firms = [f for _w, f, _t in wctx.worker_submits]
    assert len(firms) == 4 == len(set(firms))                            # every firm still done, once
    assert S._ON_SITE == {}                                              # all sites let go


def test_a_worker_switched_off_stops_and_takes_no_firm(wctx, monkeypatch):
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    add_firms(wctx, 3)
    out = S.submit_due_forms(wctx, 10, worker=2)                       # 2 side by side: worker 3 is off
    assert out["sent"] == 0 and "worker 3 is off" in out["note"] and wctx.worker_submits == []
    assert not wctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'form_try:%'")       # nothing claimed


def test_the_browser_starts_only_for_a_firm_this_worker_got(wctx, monkeypatch):
    """With several workers most picks are already taken: no Chromium is started (or worn) for those."""
    from contextlib import contextmanager
    from leadbot.forms import browser as B
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    add_firms(wctx, 3)
    monkeypatch.setattr(S, "claim_firm", lambda c, fid: False)        # another worker got each one first
    gets = []

    class Sess:
        launches = 0

        def get(self):
            gets.append(1)
            return object()

    @contextmanager
    def managed_session():
        yield Sess()

    monkeypatch.setattr(B, "managed_session", managed_session)
    out = S.submit_due_forms(wctx, 10, worker=1)
    assert gets == [] and out["sent"] == 0


def test_a_run_does_25_forms_not_10(monkeypatch, ctx):
    """The lane waits a 30 s tick between runs: 10 forms a run meant an idle 30 s every ~3 minutes."""
    seen = []
    monkeypatch.setattr("leadbot.forms.submit_due_forms", lambda c, max_n, worker=0: seen.append(max_n) or {})
    M.job_forms(ctx, worker=0)
    assert seen == [M.FORMS_PER_RUN] == [25]


# ---------------------------------------------------------------- 4. 6 workers, safely: the server's own room
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

from leadbot.forms import load_guard as LG  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def cg(tmp_path, monkeypatch):
    """A container's cgroup v2 files: 2 CPUs allowed, 6 GB memory limit."""
    monkeypatch.setattr(LG, "_samples", LG.deque(maxlen=64))
    (tmp_path / "cpu.max").write_text("200000 100000\n")
    (tmp_path / "memory.max").write_text(str(6 << 30) + "\n")
    (tmp_path / "memory.current").write_text(str(2 << 30) + "\n")
    (tmp_path / "memory.stat").write_text("anon 1000\ninactive_file 0\n")
    (tmp_path / "cpu.stat").write_text("usage_usec 0\nuser_usec 0\n")
    return tmp_path


def test_cpu_use_is_judged_against_the_containers_allowance(cg):
    assert LG.cpu_allowance(cg) == 2.0
    assert LG.cpu_pct(cg, now=100.0) is None                          # one look: nothing to compare yet
    (cg / "cpu.stat").write_text("usage_usec 9500000\n")               # 9.5 CPU-seconds in 5 s on 2 CPUs
    assert LG.cpu_pct(cg, now=105.0) == 95.0
    (cg / "cpu.stat").write_text("usage_usec 10500000\n")              # then 1 CPU-second in the next 5 s
    assert LG.cpu_pct(cg, now=110.0) == 10.0
    (cg / "cpu.stat").write_text("usage_usec 99999999\n")
    assert LG.cpu_pct(cg, now=500.0) is None                           # the last look is too old to say anything


def test_memory_counts_what_is_in_use_not_the_file_cache(cg):
    (cg / "memory.current").write_text(str(int(5.7 * (1 << 30))))
    assert LG.memory_pct(cg) == 95.0
    (cg / "memory.stat").write_text("anon 1\ninactive_file " + str(2 << 30) + "\n")
    assert LG.memory_pct(cg) == 61.7                                   # 2 GB of it is cache the kernel gives back
    (cg / "memory.max").write_text("max\n")
    assert LG.memory_pct(cg) is None                                   # no limit: never 'short'


def test_workers_3_and_up_wait_while_the_server_is_short_workers_1_2_never(cg, ctx):
    t = __import__("time").monotonic()
    LG.cpu_pct(cg, now=t - 10)
    (cg / "cpu.stat").write_text("usage_usec 19000000\n")              # 19 CPU-s in 10 s of 2 CPUs: 95%
    assert LG.hold_reason(ctx, 2, cg).startswith("server CPU 9")
    assert LG.hold_reason(ctx, 0, cg) is None and LG.hold_reason(ctx, 1, cg) is None
    (cg / "memory.current").write_text(str(int(5.5 * (1 << 30))))
    assert LG.hold_reason(ctx, 5, cg) == "server memory 92% used"
    assert LG.hold_reason(ctx, 2, Path("/nonexistent")) is None       # no cgroup files (tests, other hosts): go


def test_wait_for_room_waits_in_steps_then_gives_up_or_goes(monkeypatch, ctx):
    answers = iter(["server CPU 95% busy", "server CPU 93% busy", None])
    monkeypatch.setattr(LG, "hold_reason", lambda c, w, root=LG.CG: next(answers))
    slept = []
    assert LG.wait_for_room(ctx, 3, slept.append) == (True, 10.0, None) and slept == [5.0, 5.0]
    monkeypatch.setattr(LG, "hold_reason", lambda c, w, root=LG.CG: "server memory 90% used")
    slept.clear()
    go, waited, why = LG.wait_for_room(ctx, 3, slept.append)
    assert (go, waited, why) == (False, LG.MAX_HOLD_S, "server memory 90% used") and len(slept) == 24
    assert LG.wait_for_room(ctx, 3, slept.append, stop=lambda: True)[0] is False      # /pause: stop at once


def test_a_held_worker_takes_no_firm_and_says_why(wctx, monkeypatch):
    monkeypatch.setattr(S, "forms_cap_today", lambda c: 500)
    wctx.limits = _Limits(wctx.limits, workers=6)
    monkeypatch.setattr(LG, "hold_reason", lambda c, w, root=LG.CG: "server CPU 97% busy" if w >= 2 else None)
    add_firms(wctx, 3)
    out = S.submit_due_forms(wctx, 10, worker=4, sleep=lambda s: None)
    assert out["sent"] == 0 and out["note"] == "holding back: server CPU 97% busy" and wctx.worker_submits == []
    run = json.loads(wctx.db.one("SELECT data FROM events WHERE type='forms_run'")["data"])
    assert run["held_secs"] == LG.MAX_HOLD_S and run["pacing_secs"] == 0
    assert S.submit_due_forms(wctx, 10, worker=1, sleep=lambda s: None)["sent"] == 3        # worker 2 goes on


def test_live_config_six_workers_with_room_for_them():
    lim = yaml.safe_load((ROOT / "config" / "limits.yaml").read_text())
    assert lim["forms"]["workers"] == 6 and lim["forms"]["min_seconds_between"] == 0
    assert lim["forms"]["load_guard"] == {"enabled": True, "cpu_pct": 90, "memory_pct": 85}
    bot = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["leadbot"]
    assert bot["mem_limit"] == "6g" and float(bot["cpus"]) == 4.0           # ~0.5 GB a browser, 6 + the checker's
    from leadbot import ops
    assert ops.CHROME_ALERT >= 9 * (S.MAX_WORKERS + 2)                       # busy browsers at 03:15 are no 'leak'


def test_diag_can_show_cpus_and_container_load():
    import sys
    sys.path.insert(0, str(ROOT / "deploy" / "updater"))
    import core
    cmds = core.parse_request("nproc\nstats\nfree")
    compose = ["docker", "compose"]
    assert [c.argv(compose) for c in cmds][:2] == [
        ["nproc"], ["docker", "stats", "--no-stream", "--format",
                    "{{.Name}} cpu {{.CPUPerc}} mem {{.MemUsage}} ({{.MemPerc}}) pids {{.PIDs}}"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("stats --all")
