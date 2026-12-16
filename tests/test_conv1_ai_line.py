"""CONV1 (Ray 16 Dec 16:00 UK, via the lead): the AI personal opening line - BUILT OFF. One true sentence about the
firm from its OWN cached site text, after Ray's intro, Ray's approved message unchanged after it; any guard failure ->
Ray's standard message. Its own budget line (spend provider 'anthropic_lines', cap default 0). A fake client here:
nothing calls the real API."""
import datetime as dt
import json

import pytest

from leadbot.facts import check_form_message
from leadbot.outreach_mail import ai_line as AL
from leadbot.outreach_mail import writer as w

pytestmark = [pytest.mark.email_live, pytest.mark.pro_messages, pytest.mark.quotes_off]

SITE = ("<html><head><title>Quillbrook Block Management</title></head><body><nav>Home About</nav>"
        "<h1>Quillbrook Block Management</h1><p>We are an independent block management company looking after "
        "residential blocks of flats and leasehold developments across South West London and Surrey. Our team works "
        "with residents' management companies and right to manage companies on service charges, repairs and "
        "maintenance, health and safety and insurance.</p><p>Based in Wimbledon, we manage blocks in Wandsworth, "
        "Merton, Kingston and Sutton.</p><footer>Founded by John Smith</footer></body></html>")
GOOD = "I see you manage residential blocks of flats across South West London and Surrey."


class FakeLLM:
    available = True

    def __init__(self, answer=GOOD, db=None):
        self.answer, self.calls, self.db = answer, [], db

    def complete(self, system, user, max_tokens=600, purpose="", prefill=None, spend_provider="llm"):
        self.calls.append({"system": system, "user": user, "purpose": purpose, "provider": spend_provider})
        if self.db is not None:
            self.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                            (spend_provider, 900, 0.001, purpose))
        return self.answer


def _firm(ctx, channel="form", domain="quillbrookblocks.test"):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, "
        "form_url, score) VALUES (?,?,?,'test','verified','core','block manager',?,1,?,0.8)",
        ("Quillbrook Block Management Ltd", domain, f"https://{domain}/", channel, f"https://{domain}/contact"))
    ctx.fetcher._cache_path(f"https://{domain}/").write_text(json.dumps(
        {"url": f"https://{domain}/", "final_url": f"https://{domain}/", "status": 200, "text": SITE,
         "blocked": False, "error": None}))
    return fid


def _switch(monkeypatch, on=True, cap=1.0):
    from leadbot.limits import Limits
    real = Limits.get
    vals = {("contact_rules", "ai_personal_line"): on, ("contact_rules", "ai_line_monthly_usd"): cap}
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: vals[k] if k in vals
                        else real(self, *k, default=default))


def _msg(ctx, mid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))


def test_guard_lets_through_only_a_plain_true_sentence_about_the_firm():
    text = " ".join(SITE.split())
    assert AL.guard(GOOD, text, firm_name="Quillbrook Block Management Ltd") is None
    for bad, why in (
            ("I see you manage blocks of flats in Wimbledon. We could help.", "sentence"),
            ("We see you manage blocks of flats across Surrey.", "I see"),
            ("I see you manage blocks and our team could help you across Surrey.", "our"),
            ("I see you manage 40 blocks across South West London.", "4"),
            ("I see you manage blocks and pay under £99 for repairs in Surrey.", "£"),
            ("I see you manage blocks of flats and boilers across Surrey.", "boiler"),
            ("I see you manage blocks of flats and certified fire doors across Surrey.", "certif"),
            ("I see you manage blocks of flats across Kent and Essex.", "Kent"),            # not in their text
            ("I see John Smith runs a block management company in Surrey.", "John"),        # a person - not allowed
            ("I see you are the best block manager in South West London.", "best"),
            ("I see you manage blocks", "sentence"),
            ("NONE", "no clear fact"),
            ("I see " + "very " * 30 + "busy.", "words")):
        got = AL.guard(bad, text, firm_name="Quillbrook Block Management Ltd")
        assert got is not None, bad
        assert why.lower() in got.lower(), (bad, got)


def test_off_by_default_no_ai_call_and_rays_message_unchanged(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    fake = FakeLLM(db=ctx.db)
    ctx.llm = fake
    assert ctx.limits.get("contact_rules", "ai_personal_line") is False                # live default: OFF
    assert float(ctx.limits.get("contact_rules", "ai_line_monthly_usd")) == 0
    m = _msg(ctx, w.write_message(ctx, _firm(ctx), channel="form"))
    assert not fake.calls and GOOD not in m["body"] and m["body_variant"] != "ai-line"


def test_on_the_line_goes_after_rays_intro_and_his_message_is_unchanged(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    _switch(monkeypatch)
    fake = FakeLLM(db=ctx.db)
    ctx.llm = fake
    m = _msg(ctx, w.write_message(ctx, _firm(ctx), channel="form"))
    assert m["status"] == "drafted", m["blocked_reason"]
    p1, p2 = w.FORM_PRO_VARIANTS[m["variant"]]
    assert m["body"].startswith(f"Hello,\n\n{p1} {GOOD}\n\n{p2}"), m["body"]
    assert check_form_message(m["body"]).ok and w.words_before_signoff(m["body"]) <= w.FORM_MAX_WORDS_WITH_LINE
    assert (m["body_variant"], m["personal_line"]) == ("ai-line", 2)
    call = fake.calls[0]
    assert call["provider"] == "anthropic_lines" and "Quillbrook" in call["user"]
    assert "Home About" not in call["user"] and "John Smith" not in call["user"]     # menus / footers left out
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='anthropic_lines'") == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='llm'") == 0      # not in the main AI cap


@pytest.mark.parametrize("answer", ["I see you charge £99 for repairs across Surrey.",
                                    "I see you manage blocks for John Smith across Surrey.",
                                    "I see you manage gas boilers across Surrey.", "NONE"])
def test_a_guard_failure_sends_rays_standard_message(ctx, monkeypatch, answer):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    _switch(monkeypatch)
    ctx.llm = FakeLLM(answer, db=ctx.db)
    m = _msg(ctx, w.write_message(ctx, _firm(ctx), channel="form"))
    p1, p2 = w.FORM_PRO_VARIANTS[m["variant"]]
    assert m["body"] == w._fit(None, p1, p2, "form") and m["status"] == "drafted"
    assert m["body_variant"] != "ai-line" and not m["personal_line"]
    ev = ctx.db.one("SELECT data FROM events WHERE type='ai_line_skipped' ORDER BY id DESC LIMIT 1")
    assert ev is not None


def test_no_budget_no_call_and_no_other_sites_text(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    _switch(monkeypatch, cap=0)
    fake = FakeLLM(db=ctx.db)
    ctx.llm = fake
    w.write_message(ctx, _firm(ctx), channel="form")
    assert not fake.calls                                                              # cap 0: nothing spent
    _switch(monkeypatch, cap=1.0)
    fid = _firm(ctx, domain="otherfirm.test")
    ctx.db.execute("UPDATE firms SET website='https://someone-else.test/' WHERE id=?", (fid,))   # not their site
    assert AL.site_text(ctx, ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))) == ""
    w.write_message(ctx, fid, channel="form")
    assert not fake.calls


def test_preview_prints_examples_and_stores_or_sends_nothing(ctx, monkeypatch, capsys):
    fake = FakeLLM(db=ctx.db)
    ctx.llm = fake
    fid = _firm(ctx)
    before = ctx.db.scalar("SELECT COUNT(*) FROM messages")
    rows = AL.preview(ctx, 10, llm=fake)
    assert rows and rows[0]["line"] == GOOD and GOOD in rows[0]["message"]
    assert ctx.db.scalar("SELECT COUNT(*) FROM messages") == before                   # nothing stored
    assert fake.calls[0]["purpose"] == "ai_line_preview"
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "verified"


def test_preview_is_on_the_diagnostics_allowlist_read_only():
    import importlib.util
    import sys
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_ai", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_ai"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot outreach_mail.ai_line --preview --n 10")] == [
        ["outreach_mail.ai_line", "--preview", "--n", "10"]]
    for bad in ("leadbot outreach_mail.ai_line --send", "leadbot outreach_mail.ai_line --preview --n 50"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
