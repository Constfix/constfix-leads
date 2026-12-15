"""Ray (16 Dec 01:56): "the quotes we don't really need, waste of cost". contact_rules.firm_quotes: false -> the checker
never looks for a firm quote (no AI 'checker:fact' calls, no site-sentence pick), a firm that passes fit, area and
PECR is verified with the no-quote wording, and the writer/gate/rotation never use a stored quote either."""
import pytest

from leadbot.checker import check_firm, rules
from leadbot.checker.gate import send_gate
from leadbot.facts import check_form_message
from leadbot.outreach_mail import writer as w
from tests.test_fact_fallback import CONTACT_FORM, DOM, HOME, add, row, web  # noqa: F401  fixtures

pytestmark = [pytest.mark.quotes_off, pytest.mark.pro_messages]

FACT_HOME = HOME.replace("<p>Welcome to our website.</p>",
                         "<p>Founded in 1998, we now manage 140 blocks across Hackney.</p>")


def test_quotes_are_off_in_the_live_config(ctx):
    assert rules.quotes_on(ctx) is False
    assert ctx.limits.get("contact_rules", "firm_quotes") is False


def test_checker_makes_no_quote_call_and_verifies_with_no_quote_wording(ctx, web):
    class LLM:
        available = True
        calls = []

        def json(self, system, user, **kw):
            self.calls.append(kw.get("purpose"))
            return {"segment": "core", "firm_type": "block manager", "repair_contractor": False, "fact": "x"}
    ctx.llm = LLM()
    web["sites"][DOM] = {"/": FACT_HOME, "/contact-us": CONTACT_FORM}   # even a site WITH a quotable sentence
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert "checker:fact" not in LLM.calls
    f = row(ctx, fid)
    assert f["fact_text"] is None and f["fact_quote"] is None and f["fact_fallback"] == 1


def _verified_with_old_fact(ctx):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, channel, is_corporate, fact_text, "
        "fact_quote, fact_url, form_url) VALUES ('Quill Block Management', 'quillblocks.co.uk', "
        "'https://quillblocks.co.uk/', 'test', 'verified', 'core', 'form', 1, "
        "'Quill Block Management manages 140 blocks across Hackney', "
        "'Founded in 1998, we now manage 140 blocks across Hackney.', 'https://quillblocks.co.uk/', "
        "'https://quillblocks.co.uk/contact-us')")
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_writer_uses_no_quote_wording_even_for_an_old_stored_quote(ctx):
    f = _verified_with_old_fact(ctx)
    assert rules.is_fact_fallback(ctx, f) is True
    label, body = w.form_first(ctx, f, None, nofact=rules.is_fact_fallback(ctx, f))
    assert label.startswith("form-pro-") and "140 blocks" not in body and "I saw that" not in body
    assert check_form_message(body).ok


def test_gate_does_not_require_a_quote(ctx):
    f = _verified_with_old_fact(ctx)
    ctx.db.execute("UPDATE firms SET fact_quote=NULL, fact_url=NULL, fact_text=NULL WHERE id=?", (f["id"],))
    ok, why = send_gate(ctx, f["id"], "form", kind="first")
    assert "quote" not in (why or ""), why


def test_rotation_never_uses_the_quote_wording(ctx):
    f = _verified_with_old_fact(ctx)
    for _ in range(6):
        label, body = w.rotation_pick(ctx, f, None, "2026-12-16 10:00:00")
        assert label != "rot-2" and "140 blocks" not in body
