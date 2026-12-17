import os, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# APP1 (16 Dec, suite speed): every local test server (fixture sites, the bot's API, the dashboard) is stopped with
# shutdown(), which waits for serve_forever's poll interval - 0.5 s by default, so ~0.5-1 s per test that starts one.
# In tests the servers check for shutdown every 50 ms instead. Nothing else about them changes.
import socketserver as _socketserver

# B6 (16 Dec, suite speed): `--shards N` runs the suite in N pytest processes side by side (tests/shards.py); without
# it pytest runs exactly as before.
from tests import shards as _shards


def pytest_addoption(parser):
    _shards.addoption(parser)


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    n = _shards.wanted(config)
    return _shards.run_parent(config, n) if n else None


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    return _shards.run_shard(session)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    _shards.keep_group(config, items)          # --shard-group I/N (CI machines); nothing without it
    _shards.keep_timing(config, items)         # --shards: 'timing' tests run alone after the shards


# B6 (16 Dec, suite speed): every context builds 2 httpx clients (LLM, polite fetcher) and each client builds 2 TLS
# contexts (direct + proxy), each loading the whole CA bundle again: ~13 ms of the ~19 ms a build_context takes, on
# ~1,000 tests. Tests reach no real https site, so in tests the TLS context for the DEFAULT settings (verify on, no
# client certificate, same SSL_CERT_* environment) is built once and shared - same CA bundle, same checks. Any other
# setting builds its own as before. Production code is unchanged.
def _share_default_tls_context():
    try:
        from httpx._transports import default as _hd
    except Exception:
        return
    if getattr(_hd.create_ssl_context, "_b6_shared", False):
        return
    real = _hd.create_ssl_context
    memo: dict = {}

    def create_ssl_context(verify=True, cert=None, trust_env=True):
        if verify is not True or cert is not None:
            return real(verify=verify, cert=cert, trust_env=trust_env)
        key = (trust_env, os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR"))
        if key not in memo:
            memo[key] = real(verify=verify, cert=cert, trust_env=trust_env)
        return memo[key]
    create_ssl_context._b6_shared = True
    create_ssl_context._b6_real = real
    _hd.create_ssl_context = create_ssl_context


_share_default_tls_context()


# B6 (16 Dec, CI): tests never do real DNS. In the workspace dnspython is an offline stub (every lookup fails with
# NoNameservers); on a CI machine the real package is installed and the network is open, so the same answer is given
# here: every dnspython lookup fails as 'no name servers'. Tests that need DNS answers patch their own lookup (they
# already must, for the workspace). Production code is unchanged.
def _offline_dns():
    try:
        import dns.resolver as _r
    except Exception:
        return
    if getattr(_r, "_b6_offline", False):
        return

    def _no_dns(*a, **k):
        raise _r.NoNameservers("offline tests: no DNS")
    _r.resolve = _no_dns
    try:
        _r.Resolver.resolve = lambda self, *a, **k: _no_dns()
    except Exception:
        pass
    _r._b6_offline = True


_offline_dns()


_serve_forever = _socketserver.BaseServer.serve_forever


def _serve_forever_fast(self, poll_interval=0.05):
    return _serve_forever(self, poll_interval)


_socketserver.BaseServer.serve_forever = _serve_forever_fast

# APP1 (16 Dec, suite speed): ~1,000 tests build a fresh context; creating the schema and importing the seed was a
# good part of each. The database the ctx fixture starts from is now built ONCE (same code, same env, same seed) into
# a template file and copied for every test - the same rows, tables and indexes as before. It is rebuilt when it is
# 5 minutes old or the UK date changed (the seed rows carry created_at timestamps), and never used when a test points
# LEADBOT_LIMITS / LEADBOT_TUNABLE / LEADBOT_SEED_DIR somewhere else. import_seed still runs (it finds the seed done).
_CTX_TEMPLATE: dict = {}
_CTX_TEMPLATE_MAX_AGE_S = 300


def _ctx_template(base_dir):
    import shutil
    import time as _t
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _Z
    if any(os.environ.get(k) for k in ("LEADBOT_LIMITS", "LEADBOT_TUNABLE", "LEADBOT_SEED_DIR")):
        return None
    day = _dt.now(_Z("Europe/London")).date()
    t = _CTX_TEMPLATE.get("db")
    if t and _t.monotonic() - t[1] < _CTX_TEMPLATE_MAX_AGE_S and t[2] == day and t[0].exists():
        return t[0]
    from leadbot.context import build_context
    from leadbot.importer import import_seed
    run = base_dir / f"t{int(_t.monotonic() * 1000)}" / "run"
    old = os.environ.get("LEADBOT_DATA_DIR")
    os.environ["LEADBOT_DATA_DIR"] = str(run)
    try:
        c = build_context()
        import_seed(c.db, c.settings.seed_dir)
        c.db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.db.conn.close()
        c.db._local.conn = None
    finally:
        if old is None:
            os.environ.pop("LEADBOT_DATA_DIR", None)
        else:
            os.environ["LEADBOT_DATA_DIR"] = old
    for extra in ("-wal", "-shm"):
        p = run / f"leadbot.sqlite3{extra}"
        if p.exists() and p.stat().st_size:
            return None                     # not a single clean file: build per test as before
    tpl = run.parent / "template.sqlite3"
    shutil.copyfile(run / "leadbot.sqlite3", tpl)
    _CTX_TEMPLATE["db"] = (tpl, _t.monotonic(), day)
    return tpl


@pytest.fixture(scope="session")
def _ctx_template_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("ctx_template")


@pytest.fixture
def ctx(tmp_path, monkeypatch, _ctx_template_dir):
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DRY_RUN", "1")
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            monkeypatch.delenv(k, raising=False)
    tpl = _ctx_template(_ctx_template_dir)
    if tpl is not None:
        import shutil
        (tmp_path / "run").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tpl, tmp_path / "run" / "leadbot.sqlite3")
    from leadbot.context import build_context
    c = build_context()
    from leadbot.importer import import_seed
    import_seed(c.db, c.settings.seed_dir)
    return c


# Ray, 15 Dec 17:28: the bot never replies to leads (leadbot.outreach_mail.replies.REPLIES_TO_LEADS = False).
# Older tests that exercise the (now switched-off) reply/apology/follow-up code are marked replies_on, which turns
# the switch back on for that test only, so that code stays covered.
import pytest as _pytest_replies


def pytest_configure(config):
    config.addinivalue_line("markers", "replies_on: run with REPLIES_TO_LEADS=True (switched-off reply code)")
    config.addinivalue_line("markers", "email_live: run with Ray's 16 Dec email settings (08:00-12:00, 80-200/day)")
    config.addinivalue_line("markers", "officers_real: the real Companies House officer check (no stand-in)")
    config.addinivalue_line("markers", "live_rotation: see the live forms.rotation_days (7), not the 14 kept for older tests")
    config.addinivalue_line("markers", "pro_messages: run with Ray's live first-message set (forms.message_set pro)")
    config.addinivalue_line("markers", "quotes_off: run with the live setting contact_rules.firm_quotes false")
    config.addinivalue_line("markers", "dwell_on: keep the forms dwell time (forms.min_dwell_seconds) switched on")
    config.addinivalue_line("markers", "by_hand_off: run with the live setting forms.by_hand_list false (no list)")
    config.addinivalue_line("markers", "captcha_queue_off: run with the live setting forms.captcha_queue false")
    config.addinivalue_line("markers", "live_rotation: see the live forms.rotation_days value (not the tests' 14)")
    config.addinivalue_line("markers", "style_on: run with limits voice.style on (Sarah's style pass, STYLE 17 Dec)")
    config.addinivalue_line("markers", "social_on: run with limits voice.social on (moods, small talk, persona; HUMAN2)")
    config.addinivalue_line("markers", "expressive_on: run with limits voice.expressive on (SARAH-VOICE delivery tags)")
    config.addinivalue_line("markers", "live_osm: see the live OpenStreetMap switch (off), not the tests' on")
    config.addinivalue_line("markers", "live_directories: see the live TPO/RICS switches (off), not the tests' on")
    config.addinivalue_line("markers", "live_voice: see the live voice switch (test calls only), not the tests' off")
    # B6: a test that takes 15 s or more of real time (a whole run of the forms lane in a real browser). It still runs
    # in every normal and full run; `-m "not slow"` leaves these out of a quick local run only.
    config.addinivalue_line("markers", "slow: 15 s+ end-to-end test (still in the full suite; -m 'not slow' skips)")
    # B6: a wall-clock / concurrency bound (s per call, peak lookups in flight): under --shards it runs after the
    # shards in one process on its own, so other processes' CPU load can't break it; in a plain run nothing changes
    config.addinivalue_line("markers", "timing: wall-clock bound - run alone after the shards under --shards")


@_pytest_replies.fixture(autouse=True)
def _replies_switch(request, monkeypatch):
    if request.node.get_closest_marker("replies_on"):
        from leadbot.outreach_mail import replies as _r
        monkeypatch.setattr(_r, "REPLIES_TO_LEADS", True)
    yield


# Agent 4, 15 Dec: real form sends wait until the page has been open ~20-35 s (forms.min_dwell_seconds). Tests that
# send with the real time.sleep would each wait that long, so the dwell is off in tests unless marked dwell_on
# (tests/test_autoack_dwell.py covers it).
# Ray (16 Dec): firm quotes are off live (contact_rules.firm_quotes: false). Older tests were written for the quote
# wording, so quotes stay on in tests unless marked quotes_off (tests/test_quotes_off.py covers the live setting).
@_pytest_replies.fixture(autouse=True)
def _quotes_switch(request, monkeypatch):
    if not request.node.get_closest_marker("quotes_off"):
        from leadbot.checker import rules as _r
        monkeypatch.setattr(_r, "quotes_on", lambda ctx: True)
        try:
            from leadbot.outreach_mail import writer as _w
            monkeypatch.setattr(_w, "quotes_on", lambda ctx: True)
        except Exception:
            pass
    yield


# Ray (16 Dec 02:02): live first form messages are his "pro" set (forms.message_set: pro). Older tests check the
# per-angle set, so they run with message_set 'angles' unless marked pro_messages (tests/test_form_pro_messages.py).
@_pytest_replies.fixture(autouse=True)
def _message_set_switch(request, monkeypatch):
    if not request.node.get_closest_marker("pro_messages"):
        from leadbot.outreach_mail import writer as _w
        monkeypatch.setattr(_w, "_message_set", lambda ctx: "angles", raising=False)
    yield


# agent 6 (16 Dec): Companies House profiles are remembered for an hour in-process; tests reuse company numbers with
# different profiles, so the memory starts empty for every test.
@_pytest_replies.fixture(autouse=True)
def _ch_rate_fresh():
    """STARTUP1: the process-wide Companies House limiter starts empty in every test (a 429 in one test never makes the
    next one wait)."""
    from leadbot import ch_rate
    ch_rate.LIMITER.reset()
    yield
    ch_rate.LIMITER.reset()


@_pytest_replies.fixture(autouse=True)
def _ch_profile_memory():
    from leadbot.checker import apis as _apis
    _apis._PROFILES.clear()
    yield
    _apis._PROFILES.clear()


@_pytest_replies.fixture(autouse=True)
def _dwell_switch(request, monkeypatch):
    if not request.node.get_closest_marker("dwell_on"):
        from leadbot.forms import submit as _s
        monkeypatch.setattr(_s, "_dwell_target", lambda ctx: 0.0)
    yield


# Agent 10, 16 Dec: the Certificate Transparency feed (leadbot.finder.ctlog) reads crt.sh. Tests never touch the
# network: by default crt.sh "can't be reached"; tests that need answers patch ctlog._http_get themselves.
@_pytest_replies.fixture(autouse=True)
def _no_crtsh(monkeypatch):
    from leadbot.finder import ctlog as _ct
    monkeypatch.setattr(_ct, "_http_get", lambda ctx, url: (0, "", "no network in tests"))
    yield


# ENH2, 16 Dec: the email lane checks the address's MX just before sending (outreach_mail.address_rules). Tests never
# do DNS: by default every domain has a mail server; tests that need 'no MX' patch address_rules.MX_LOOKUP themselves.
@_pytest_replies.fixture(autouse=True)
def _no_dns_mx(monkeypatch):
    from leadbot.outreach_mail import address_rules as _ar
    monkeypatch.setattr(_ar, "MX_LOOKUP", lambda d: True)
    yield


# Lead 16 Dec (Ray: never directors' emails): the email lane checks a named address against the company's Companies
# House officers (checker/officers.py; fails closed when they can't be known). Tests never call Companies House: by
# default the company has no officers on record; tests of the rule itself are marked officers_real.
@_pytest_replies.fixture(autouse=True)
def _officers_none(request, monkeypatch):
    if request.node.get_closest_marker("officers_real"):
        yield
        return
    from leadbot.checker import officers as _of
    monkeypatch.setattr(_of, "officers", lambda ctx, no, lookup=True: [])
    yield


# IMP4 (Ray 16 Dec 03:12-03:14): cold email now runs 08:00-12:00 on weekdays (email.cold_window), sales@ starts at
# 80/day (+10 after 2 healthy days, max 200) and the per-mailbox gap floor is 60 s. The older email tests were written
# for the 15 Dec settings (send_window 08:00-17:30, 50/day +5 after 3 healthy days, max 70, 300 s floor), so they run
# with those values unless marked email_live (tests/test_big_managers.py covers the live settings).
_OLD_EMAIL = {("email", "cold_window"): None,
              ("email", "sales_mailbox", "per_weekday"): {0: 50, 1: 50, 2: 50, 3: 50, 4: 50, 5: 0, 6: 0},
              ("email", "sales_mailbox", "ramp_step"): 5,
              ("email", "sales_mailbox", "max_per_day"): 70,
              ("email", "big_manager_min_blocks"): 10 ** 9,          # big block managers stay on forms here
              ("email", "portal_users_to_email"): []}                # and so do Fixflo / Dwellant users
_USE_DEFAULT = (("email", "min_seconds_between"), ("email", "sales_mailbox", "healthy_days_before_raise"))


@_pytest_replies.fixture(autouse=True)
def _email_settings_switch(request, monkeypatch):
    if not request.node.get_closest_marker("email_live"):
        from leadbot.limits import Limits
        real = Limits.get

        def get(self, *keys, default=None):
            if keys in _OLD_EMAIL:
                v = _OLD_EMAIL[keys]
                return default if v is None else v
            if keys in _USE_DEFAULT:
                return default
            return real(self, *keys, default=default)
        monkeypatch.setattr(Limits, "get", get)
    yield


# Ray (16 Dec 04:04 Tbilisi, "i never asked for this"): no send-by-hand list live (forms.by_hand_list: false). Older
# tests check the list itself, so it stays on in tests unless marked by_hand_off (tests/test_by_hand_off.py).
@_pytest_replies.fixture(autouse=True)
def _by_hand_switch(request, monkeypatch):
    if not request.node.get_closest_marker("by_hand_off"):
        from leadbot.forms import by_hand as _bh
        monkeypatch.setattr(_bh, "enabled", lambda limits: True)
    yield


# Ray (16 Dec 04:57, "skip"): no CAPTCHA queue live (forms.captcha_queue: false). The CAPTCHA-helper tests check the
# queue itself, so it stays allowed in tests unless marked captcha_queue_off (tests/test_captcha_skip.py).
@_pytest_replies.fixture(autouse=True)
def _captcha_queue_switch(request, monkeypatch):
    if not request.node.get_closest_marker("captcha_queue_off"):
        from leadbot.assist import core as _ac
        monkeypatch.setattr(_ac, "queue_allowed", lambda ctx: True)
    yield


# Lead, 16 Dec 15:14 UK: Ray set forms.rotation_days 7 (was 14) in config/limits.yaml. The existing rotation /
# gate / report tests were written for 14 days and still check the rotation LOGIC, so they keep 14 unless a test is
# marked @pytest.mark.live_rotation (which sees the live file value; see test_rotation_live_value).
_ROT14: dict = {}


@_pytest_replies.fixture(autouse=True)
def _rotation_14(request, monkeypatch):
    if request.node.get_closest_marker("live_rotation"):
        yield
        return
    from leadbot import limits as _lm
    _orig = _lm.Limits.__init__

    def _init(self, path, *a, **k):
        _orig(self, path, *a, **k)
        if str(self.base("forms", "rotation_days", default="")) == "7":
            # one shared read-only copy per file (APP1 shared parse); keyed with the voice switch too, so a copy made
            # with voice pinned off (_voice_off_in_tests) is never handed to a live_voice test
            key = (self.sha256, str(self.base("voice", "enabled", default="")))
            fz = _ROT14.get(key)
            if fz is None:
                d = _lm.thaw(self._base)
                d["forms"]["rotation_days"] = 14
                fz = _ROT14[key] = _lm._freeze(d)
            object.__setattr__(self, "_base", fz)
            object.__setattr__(self, "_data", fz)
    monkeypatch.setattr(_lm.Limits, "__init__", _init)
    yield


# Lead 17 Dec: limits voice.enabled true + monthly_cap_gbp 5 (TEST CALLS ONLY, voice.test_only). The voice tests check
# the call LOGIC with their own switches, so in tests voice is pinned OFF (enabled false, cap 0) unless a test is
# marked @pytest.mark.live_voice (which sees the live file: see test_live_voice_config). A test that sets its own
# voice values (a limits wrapper over the base) keeps them.
_VOICE_OFF: dict = {}


@_pytest_replies.fixture(autouse=True)
def _voice_off_in_tests(request, monkeypatch):
    if request.node.get_closest_marker("live_voice"):
        yield
        return
    from collections.abc import Mapping as _Mapping

    from leadbot import limits as _lm
    _orig = _lm.Limits.__init__

    def _init(self, path, *a, **k):
        _orig(self, path, *a, **k)
        v = self.base("voice", default=None)
        if isinstance(v, _Mapping) and (v.get("enabled") or v.get("monthly_cap_gbp")):
            key = (self.sha256, str(self.base("forms", "rotation_days", default="")))
            fz = _VOICE_OFF.get(key)
            if fz is None:
                d = _lm.thaw(self._base)
                d["voice"]["enabled"], d["voice"]["monthly_cap_gbp"] = False, 0
                fz = _VOICE_OFF[key] = _lm._freeze(d)
            object.__setattr__(self, "_base", fz)
            object.__setattr__(self, "_data", fz)
    monkeypatch.setattr(_lm.Limits, "__init__", _init)
    yield


# Lead, 16 Dec: OpenStreetMap is switched OFF in production (overpass robots.txt disallows /api/). The older OSM tests
# still exercise its logic, so it counts as on in tests unless a test is marked @pytest.mark.live_osm.
@_pytest_replies.fixture(autouse=True)
def _osm_on_in_tests(request, monkeypatch):
    if not request.node.get_closest_marker("live_osm"):
        from leadbot.finder import osm as _osm
        monkeypatch.setattr(_osm, "_enabled", lambda ctx: True)
    yield


# TPO and RICS are OFF live since 16 Dec 2026 (their terms: TPO forbids copying/storing, RICS forbids scraping). Their
# parsers stay tested with them on, unless a test is marked @pytest.mark.live_directories.
@pytest.fixture(autouse=True)
def _terms_off_directories_on_in_tests(request, monkeypatch):
    if not request.node.get_closest_marker("live_directories"):
        from leadbot.finder import directories as _dirs
        for _c in _dirs.DIRECTORIES:
            if _c.get("name") in ("tpo", "rics"):
                monkeypatch.setitem(_c, "enabled", True)
        monkeypatch.setattr(_dirs, "TERMS_OFF", frozenset())
    yield


# STYLE 17 Dec: limits voice.style (fresh reactions, an 'um' after the reaction on about half her turns, contractions,
# plain words, a light reaction tag) changes Sarah's model words on purpose. The older voice tests check other logic
# against exact model words, so in tests the style pass is off unless a test is marked @pytest.mark.style_on
# (tests/test_style_voice.py, which also replays the BRAIN / TIMING calls with it on).
@pytest.fixture(autouse=True)
def _style_off_in_tests(request, monkeypatch):
    if not request.node.get_closest_marker("style_on"):
        from leadbot.voice import style as _st
        _real = _st.settings
        monkeypatch.setattr(_st, "settings", lambda cfg: {**_real(cfg), "style": False})
    yield


# HUMAN2 17 Dec: limits voice.social (mood notes and tags, small talk, Ray's persona on briefed calls) changes her
# words and tags on purpose. Older voice tests pin exact words, so in tests it is off unless a test is marked
# @pytest.mark.social_on (tests/test_human2_social.py). Her human-life claims are dropped in check_reply either way.
@pytest.fixture(autouse=True)
def _social_off_in_tests(request, monkeypatch):
    if not request.node.get_closest_marker("social_on"):
        from leadbot.voice import social as _so
        monkeypatch.setattr(_so, "on", lambda cfg: False)
    yield


# SARAH-VOICE 18 Dec: limits voice.expressive (the delivery fits the turn: '[calm]' and no '!' to an annoyed caller,
# '[warmly]' to a problem, one '[cheerfully]' pitch line) adds tags to her voice text on robot calls / Ray's test phone.
# Older voice tests pin exact voice text with robot switches on, so in tests it is off unless a test is marked
# @pytest.mark.expressive_on (tests/test_sarahvoice.py).
@pytest.fixture(autouse=True)
def _expressive_off_in_tests(request, monkeypatch):
    if not request.node.get_closest_marker("expressive_on"):
        from leadbot.voice import delivery as _dl
        monkeypatch.setattr(_dl, "on", lambda session: False)
    yield
