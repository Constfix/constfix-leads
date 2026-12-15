"""INV4: the own-website self-test runs the real forms path, but only on our own site and only once per 20 h."""
from leadbot.forms import selftest as T
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures


def test_guards_without_a_browser(ctx):
    assert T.run(ctx, start="https://someagent.co.uk/")["why"].startswith("self-test only runs on ConstFix")
    assert "--confirm" in T.run(ctx, send=True)["why"]
    ctx.db.kv_set(T.KV_LAST, "9999999999")
    assert "last 20 hours" in T.run(ctx, send=True, confirm=T.CONFIRM)["why"]
    assert T.own_site("https://www.constfix.co.uk/contact/") and not T.own_site("https://constfix.co.uk.evil.test/")


def test_dry_run_then_one_send_on_an_allowed_host(fctx, site, browser):
    hosts = {"127.0.0.1"}
    r = T.run(fctx, browser=browser, start=f"{site}/contact.html", allow_hosts=hosts)
    assert r["ok"] and r["why"].startswith("dry run") and not Handler.posts, r
    r = T.run(fctx, browser=browser, start=f"{site}/contact.html", allow_hosts=hosts, send=True, confirm=T.CONFIRM)
    assert r["submitted"] and r["status"] in ("sent", "sent_unconfirmed"), r
    posted = dict(Handler.posts)
    msg = next(v for k, v in posted.items())["message"]
    assert "TEST - ConstFix lead bot self-test" in msg and r["ref"] in msg
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_selftest'") == 1
    assert fctx.db.scalar("SELECT COUNT(*) FROM messages") == 0                    # nothing counts as a contact
    again = T.run(fctx, browser=browser, start=f"{site}/contact.html", allow_hosts=hosts, send=True, confirm=T.CONFIRM)
    assert "last 20 hours" in again["why"]


def test_diagnostics_allowlist_only_fixed_options():
    from deploy.updater import core
    assert len(core.parse_request("leadbot forms.selftest\nleadbot forms.selftest --send --confirm OWN-SITE-TEST\n")) == 2
    for bad in ("leadbot forms.selftest --send --confirm yes\n", "leadbot forms.selftest --start https://x.co.uk\n"):
        try:
            core.parse_request(bad)
            assert False, bad
        except core.RequestRejected:
            pass
