"""CONV1 (R3 live-chat card 1): the read-only chat-widget probe - page cache only, nothing written."""
import hashlib
import json

import pytest

from leadbot.forms import chat as CH
from leadbot.tools import chatprobe as CP

PAGES = {
    "tawkfirm.test": '<script src="https://embed.tawk.to/abc/default"></script><p>Leave a message</p>',
    "tidiofirm.test": '<script src="//code.tidio.co/xyz.js" async></script>',
    "intercomfirm.test": "<script>window.intercomSettings = {app_id: 'x'};</script>"
                         '<script src="https://widget.intercom.io/widget/x"></script>',
    "gtmfirm.test": '<script src="https://www.googletagmanager.com/gtm.js?id=GTM-1"></script>',
    "formfirm.test": '<script src="https://cdn.livechatinc.com/tracking.js"></script>',
}


def _cache(cache_dir, domain, html):
    for u in (f"https://{domain}/",):
        (cache_dir / (hashlib.sha256(u.encode()).hexdigest() + ".json")).write_text(json.dumps({"text": html}))


@pytest.fixture
def probe_ctx(ctx, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    rows = [("tawkfirm.test", "verified", "email", None), ("tidiofirm.test", "verified", "none", None),
            ("intercomfirm.test", "rejected", None, "no usable form without CAPTCHA, no email (no contact form found)"),
            ("gtmfirm.test", "verified", "email", None), ("formfirm.test", "verified", "form", None),
            ("missing.test", "verified", "email", None),
            ("nosales.test", "rejected", None, "no usable form without CAPTCHA, no email (site says no sales approaches)")]
    for d, st, ch, why in rows:
        ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, reject_reason) "
                      "VALUES (?,?,?,?,?,?,?)", (d, d, f"https://{d}/", "test", st, ch, why))
        if d in PAGES:
            _cache(cache, d, PAGES[d])
    return ctx, cache


def test_probe_counts_widgets_by_group_from_the_cache_only(probe_ctx):
    ctx, cache = probe_ctx
    before = (ctx.db.scalar("SELECT COUNT(*) FROM events"), ctx.db.scalar("SELECT COUNT(*) FROM kv"))
    res = CP.probe(ctx.db, cache)
    assert res["by"]["email"]["tawk"] == 1 and res["by"]["none"]["tidio"] == 1
    assert res["by"]["rejected_no_form"]["intercom"] == 1 and res["by"]["form"]["livechat"] == 1
    assert res["misses"]["email"] == 1 and res["gtm"]["email"] == 1 and res["offline_words"]["email"] == 1
    assert res["firms"]["rejected_no_form"] == 1                      # 'no sales approaches' left out
    text = CP.render(res)
    assert "Offline-form-capable firms without a usable form" in text and ": 1 (+ Tidio 1" in text
    assert (ctx.db.scalar("SELECT COUNT(*) FROM events"), ctx.db.scalar("SELECT COUNT(*) FROM kv")) == before


def test_signatures_and_offline_capable_set():
    assert CH.providers_in('<script src="https://v2.zopim.com/?x"></script>') == ["zendesk_classic"]
    assert "olark" in CH.providers_in("<script src='//static.olark.com/jsclient/loader.js'></script>")
    assert CH.providers_in("<p>contact us</p>") == []
    assert {"tawk", "livechat", "zendesk_classic", "olark", "jivo", "smartsupp"} == CH.OFFLINE_CAPABLE


def test_probe_is_on_the_diagnostics_allowlist():
    import importlib.util
    import sys
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_chat", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_chat"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot tools.chatprobe --report --examples 5")] == [
        ["tools.chatprobe", "--report", "--examples", "5"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot tools.chatprobe --live 5")
