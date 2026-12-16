"""Agent 4, 15 Dec (why so few auto-replies): the forms lane keeps the form page open ~20-35 s before Send
(forms.min_dwell_seconds + jitter) and waits for the site's own hidden check fields (nonce, Akismet ak_js, CleanTalk
JS check) to be filled by the site's own script - never filling them itself."""
import json
import time

import pytest

from leadbot.forms import browser as B
from leadbot.forms import submit as S
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


# ---------------------------------------------------------------- dwell time
@pytest.mark.dwell_on
def test_dwell_is_off_in_config(ctx):
    """15 Dec: the randomised 'like a person' wait only exists to get past sites' time-trap anti-bot checks - that's
    disguising the bot, so it stays off. Waiting for the page's own scripts (hidden_token_wait_seconds) stays on."""
    assert float(ctx.limits.get("forms", "min_dwell_seconds")) == 0
    assert float(ctx.limits.get("forms", "dwell_jitter")) == 0
    assert S._dwell_target(ctx) == 0.0
    assert float(ctx.limits.get("forms", "hidden_token_wait_seconds")) > 0


@pytest.mark.dwell_on
def test_dwell_zero_turns_it_off(ctx, monkeypatch):
    class L:
        def get(self, *k, default=None):
            return 0 if k == ("forms", "min_dwell_seconds") else ctx.limits.get(*k, default=default)
    monkeypatch.setattr(ctx, "limits", L(), raising=False)
    assert S._dwell_target(ctx) == 0.0


def test_dwell_waits_only_the_remainder_in_short_steps(fctx):
    sleeps = []
    assert S._dwell(fctx, sleeps.append, time.monotonic() - 5, 30) is True
    assert 24.5 <= sum(sleeps) <= 25.5 and max(sleeps) <= 10           # 5 s already open: ~25 s more
    sleeps.clear()
    assert S._dwell(fctx, sleeps.append, time.monotonic() - 40, 30) is True
    assert sleeps == []                                                 # pacing already covered it


def test_dwell_stops_when_paused(fctx):
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        fctx.db.kv_set("paused", "1")

    assert S._dwell(fctx, sleep, time.monotonic(), 30) is False
    assert len(sleeps) == 1


# ---------------------------------------------------------------- the site's hidden check fields
def _open(browser, url):
    page = B.new_page(browser)
    B.goto(page, url)
    info = B.analyse(page)
    return page, info["forms"][0]


def test_hidden_tokens_seen_and_honeypots_ignored(fctx, site, browser):
    page, form = _open(browser, f"{site}/tokens.html")
    try:
        toks = {t["name"]: t["empty"] for t in B.hidden_tokens(page, form)}
        assert toks.get("_wpnonce") is False                            # server-filled nonce: fine
        assert "ak_js" in toks                                          # Akismet stamp (placeholder or real)
        assert "_wpcf7_posted_data_hash" not in toks                    # empty by design
        assert not any("ak_hp" in n for n in toks)                      # honeypots must stay empty: never checked
        seen, empty = S._token_check(fctx, page, form)                  # waits for the site's own script
        assert "ak_js" in seen and empty == []
        stamp = page.locator('[name="ak_js"]').get_attribute("value")
        assert len(stamp) >= 12                                         # the site's script did it, not us
    finally:
        B.close_page(page)


def test_token_regexes():
    import re
    ex, sk = re.compile(B.TOKEN_EXPECT, re.I), re.compile(B.TOKEN_SKIP, re.I)
    want = ["_wpnonce", "_fluentform_3_fluentformnonce", "csrf_token", "_token", "authenticity_token",
            "__RequestVerificationToken", "ak_js", "ct_checkjs", "ct_bot_detector_event_token", "form_time",
            "security", "js_enabled", "timestamp"]
    skip = ["ak_hp_textarea", "g-recaptcha-response", "h-captcha-response", "cf-turnstile-response",
            "_wpcf7_posted_data_hash", "honeypot_token"]
    assert all(ex.search(n) and not sk.search(n) for n in want), [n for n in want if not ex.search(n) or sk.search(n)]
    assert all(sk.search(n) for n in skip)
    assert not any(ex.search(n) for n in ["your-name", "message", "posts", "contacts", "_wpcf7", "page_id"])


# ---------------------------------------------------------------- end to end through the forms lane
def _firm(c, site, page):
    fid = add_firm(c, site, page)
    return c.db.one("SELECT * FROM firms WHERE id=?", (fid,))


@pytest.mark.dwell_on
def test_send_records_tokens_without_dwell(fctx, site, browser):
    fctx.settings.dry_run = False
    firm = _firm(fctx, site, "tokens.html")
    sleeps = []
    assert S._process(fctx, None, browser, firm, sleeps.append) == "sent"
    assert sum(sleeps) <= 10                                  # no dwell wait (off), only page-script waits
    ev = json.loads(fctx.db.scalar("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (firm["id"],)))
    assert "ak_js" in ev["tokens"] and ev["tokens_empty"] == [] and "dwell" in ev
    posted = dict(Handler.posts)["/submit"]
    assert len(posted["ak_js"]) >= 12 and posted["_wpnonce"] == "a1b2c3d4e5"   # the site's own values went with it
    assert posted.get("ak_hp_textarea", "") == ""


def test_empty_site_token_retries_once_then_sends_flagged(fctx, site, browser, monkeypatch):
    fctx.settings.dry_run = False
    real_get = type(fctx.limits).get                         # APP1 suite speed: this token never fills, so the wait
    monkeypatch.setattr(type(fctx.limits), "get", lambda self, *k, default=None:  # always runs out: 2 s, not 8 s, twice
                        2 if k == ("forms", "hidden_token_wait_seconds") else real_get(self, *k, default=default))
    firm = _firm(fctx, site, "tokens_dead.html")
    out = S._process(fctx, None, browser, firm, lambda s: None)
    assert out == "retry_later" and not Handler.posts                    # not clicked
    m = fctx.db.one("SELECT status, blocked_reason FROM messages WHERE firm_id=?", (firm["id"],))
    assert m["status"] == "blocked" and "ct_checkjs" in m["blocked_reason"]
    ev = json.loads(fctx.db.scalar("SELECT data FROM events WHERE type='form_token_empty' AND firm_id=?",
                                   (firm["id"],)))
    assert ev["fields"] == ["ct_checkjs"] and ev["action"] == "retry another day"
    assert fctx.db.kv_get(f"form_retry:{firm['id']}") == "1"
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (firm["id"],)) == "form"   # still a form lead

    firm = fctx.db.one("SELECT * FROM firms WHERE id=?", (firm["id"],))  # another day: goes, flagged
    assert S._process(fctx, None, browser, firm, lambda s: None) == "sent"
    posted = dict(Handler.posts)["/submit"]
    assert posted.get("ct_checkjs", "") == ""                            # we never fill it ourselves
    ev = json.loads(fctx.db.scalar("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (firm["id"],)))
    assert ev["tokens_empty"] == ["ct_checkjs"]
    acts = [json.loads(r["data"])["action"] for r in
            fctx.db.all("SELECT data FROM events WHERE type='form_token_empty' AND firm_id=? ORDER BY id", (firm["id"],))]
    assert acts == ["retry another day", "sent anyway"]
