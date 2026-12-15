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


@_pytest_replies.fixture(autouse=True)
def _replies_switch(request, monkeypatch):
    if request.node.get_closest_marker("replies_on"):
        from leadbot.outreach_mail import replies as _r
        monkeypatch.setattr(_r, "REPLIES_TO_LEADS", True)
    yield
