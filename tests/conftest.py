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
    config.addinivalue_line("markers", "email_live: run with Ray's 16 Dec email settings (08:00-12:00, 80-200/day)")
    config.addinivalue_line("markers", "pro_messages: run with Ray's live first-message set (forms.message_set pro)")
    config.addinivalue_line("markers", "quotes_off: run with the live setting contact_rules.firm_quotes false")
    config.addinivalue_line("markers", "dwell_on: keep the forms dwell time (forms.min_dwell_seconds) switched on")
    config.addinivalue_line("markers", "by_hand_off: run with the live setting forms.by_hand_list false (no list)")
    config.addinivalue_line("markers", "captcha_queue_off: run with the live setting forms.captcha_queue false")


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
