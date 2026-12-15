import os, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DRY_RUN", "1")
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            monkeypatch.delenv(k, raising=False)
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
    config.addinivalue_line("markers", "dwell_on: keep the forms dwell time (forms.min_dwell_seconds) switched on")


@_pytest_replies.fixture(autouse=True)
def _replies_switch(request, monkeypatch):
    if request.node.get_closest_marker("replies_on"):
        from leadbot.outreach_mail import replies as _r
        monkeypatch.setattr(_r, "REPLIES_TO_LEADS", True)
    yield


# Agent 4, 15 Dec: real form sends wait until the page has been open ~20-35 s (forms.min_dwell_seconds). Tests that
# send with the real time.sleep would each wait that long, so the dwell is off in tests unless marked dwell_on
# (tests/test_autoack_dwell.py covers it).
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
