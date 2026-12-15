"""Agent 13 (coordinator, 15 Dec): fact fallback. A firm that passed fit, area and PECR but has no quotable fact on
its own site is verified anyway (firms.fact_fallback=1) and gets the no-fact wording: no firm-specific sentence,
MEMORY facts about ConstFix only, the same phrase checker, messages.fact_fallback=1 so reply rates compare."""
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401
from leadbot import reply_rates as rr
from leadbot.checker import apis, check_firm, rules
from leadbot.checker.gate import send_gate
from leadbot.facts import MAY_NAME_CLIENTS, check_form_message, check_text
from leadbot.http import PoliteFetcher
from leadbot.outreach_mail import writer as w

DOM = "quillblocks.co.uk"
NAME = "Quill Block Management"
# a block manager's site with nothing the fact picker can quote (no numbers, areas or years about the firm)
HOME = f"""<html><head><title>{NAME} | Block management</title>
<meta name="description" content="Block management and RTM managing agent."></head>
<body><nav><a href="/contact-us">Contact</a></nav><h1>Block management for leaseholders</h1>
<p>Welcome to our website.</p>
<footer><p>{NAME} Ltd. Registered in England and Wales No. 07654321. Office: 10 Mare Street, London E8 1AA.</p>
</footer></body></html>"""
CONTACT_FORM = """<html><body><h2>Contact us</h2>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""
CH = {"company_name": "QUILL BLOCK MANAGEMENT LTD", "company_number": "07654321", "company_status": "active",
      "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"}}


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"sites": {}, "ch": {"07654321": CH}}

    def handler(req):
        host, path = req.url.host, req.url.path
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": []})
        pages = state["sites"].get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)
    return state


def add(ctx, **kw):
    cols = {"name": NAME, "domain": DOM, "website": f"https://{DOM}/", "source": "test", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_switch_is_on_in_limits(ctx):
    assert rules.fact_fallback_on(ctx) is True
    assert ctx.limits.get("contact_rules", "require_fact_quote") is True        # the rule itself stays


def test_no_fact_with_a_plain_form_is_verified(ctx, web):
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert f["fact_text"] is None and f["fact_quote"] is None and f["fact_fallback"] == 1
    assert (f["channel"], f["is_corporate"], f["company_no"]) == ("form", 1, "07654321")


def test_switch_off_rejects_as_before(ctx, web, monkeypatch):
    monkeypatch.setattr(rules, "fact_fallback_on", lambda c: False)
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"] == "no verifiable fact"


def test_no_fact_and_no_way_to_reach_them_is_still_rejected(ctx, web):
    web["sites"][DOM] = {"/": HOME, "/contact-us": "<html><body><p>Call us.</p></body></html>"}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith("no usable form without CAPTCHA, no email")


def test_firm_with_a_fact_is_not_marked(ctx, web):
    web["sites"][DOM] = {"/": HOME.replace("<p>Welcome to our website.</p>",
                                           "<p>Founded in 1998, we now manage 140 blocks across Hackney.</p>"),
                         "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert f["fact_fallback"] == 0 and "140 blocks" in f["fact_quote"]


def test_rescued_no_fact_firm_skips_the_ai(ctx, web):
    class LLM:
        available = True
        calls = []

        def json(self, system, user, **kw):
            self.calls.append(kw.get("purpose"))
            return {"segment": "core", "firm_type": "block manager", "repair_contractor": False, "fact": ""}
    ctx.llm = LLM()
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    ctx.db.kv_set(f"fact_nollm:{fid}", "1")
    assert check_firm(ctx, fid) == "verified"
    assert "checker:fact" not in LLM.calls
    assert ctx.db.kv_get(f"fact_nollm:{fid}") == "used"


# ---------------------------------------------------------------- the wording
def nofact_firm(ctx, n, segment="core", angle=None, channel="form", ftype=None):
    dom = f"nf{n}.co.uk"
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, angle, firm_type, channel, form_url, "
        "is_corporate, fact_fallback) VALUES (?,?,?,?,?,?,?,?,?,?,1,1)",
        (f"Nofact {n} Ltd", dom, f"https://{dom}/", "test", "verified", segment, angle, ftype, channel,
         f"https://{dom}/contact"))


def msg(ctx, mid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))


def test_every_no_fact_form_wording_reads_naturally_and_passes(ctx):
    others = set(MAY_NAME_CLIENTS[4:])
    angles = {"approved_contractor": "core", "two_way_referrals": "finders", "reinstatement": "event_driven",
              "white_label_install_support": "sellers"}
    n = 0
    for angle, seg in angles.items():
        for label in w.FORM_VARIANTS[angle]:
            n += 1
            ctx.tunables.set(["forms", "variant_weights"],
                             {v + w.NOFACT: (100.0 if v == label else 1.0) for v in w.FORM_VARIANTS[angle]}, "test")
            fid = nofact_firm(ctx, n, seg, angle, ftype="fire risk assessor" if seg == "finders" else None)
            m = msg(ctx, w.write_message(ctx, fid, "first", "form"))
            assert m["status"] == "drafted", (label, m["blocked_reason"])
            assert m["variant"] == label + "-nf" and m["fact_fallback"] == 1
            body = m["body"]
            assert body.startswith("Hello,\n\nI'm Ray from ConstFix Ltd"), body       # opens with who we are
            assert "I saw that" not in body and f"Nofact {n}" not in body               # nothing about the firm
            assert "  " not in body and " ." not in body and "\n\n." not in body
            assert check_form_message(body).ok and check_text(body, require_signature=False, max_words=90).ok
            assert w.words_before_signoff(body) <= w.FORM_MAX_WORDS
            assert not any(x in body for x in others)
            assert "£" not in body or "£120 + VAT" in body


def test_no_fact_email_wording(ctx):
    for i, label in enumerate(w.EMAIL_VARIANTS["approved_contractor"]):
        fid = nofact_firm(ctx, 100 + i, channel="email")
        ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                      "mx_ok, verify_status) VALUES (?,?,1,?,?,1,1,'good')",
                      (fid, f"info@nf{100 + i}.co.uk", f"https://nf{100 + i}.co.uk/contact", "own_site"))
        ctx.tunables.set(["email", "body_variant_weights"],
                         {v + w.NOFACT: (100.0 if v == label else 1.0) for v in w.EMAIL_VARIANTS["approved_contractor"]},
                         "test")
        m = msg(ctx, w.write_message(ctx, fid, "first", "email"))
        assert m["status"] == "drafted", m["blocked_reason"]
        assert m["body_variant"] == label + "-nf" and m["fact_fallback"] == 1
        assert "I saw that" not in m["body"] and "\n\nI'm Ray from ConstFix Ltd" in m["body"]


def test_firm_not_marked_still_needs_a_fact(ctx):
    fid = nofact_firm(ctx, 200)
    ctx.db.execute("UPDATE firms SET fact_fallback=0 WHERE id=?", (fid,))
    m = msg(ctx, w.write_message(ctx, fid, "first", "form"))
    assert m["status"] == "blocked" and "no personal fact" in m["blocked_reason"] and m["fact_fallback"] == 0


def test_switch_off_blocks_the_no_fact_wording(ctx, monkeypatch):
    monkeypatch.setattr(rules, "fact_fallback_on", lambda c: False)
    m = msg(ctx, w.write_message(ctx, nofact_firm(ctx, 201), "first", "form"))
    assert m["status"] == "blocked" and "no personal fact" in m["blocked_reason"]


def test_gate_lets_fallback_firms_past_the_quote_rule_only(ctx):
    fid = nofact_firm(ctx, 300)
    ok, reason = send_gate(ctx, fid, "form", "first")
    assert reason != "no fact quote (no quote, no send)"
    ctx.db.execute("UPDATE firms SET fact_fallback=0 WHERE id=?", (fid,))
    ok, reason = send_gate(ctx, fid, "form", "first")
    assert not ok and reason == "no fact quote (no quote, no send)"


def test_groups_and_names(ctx):
    g = w.variant_groups()
    assert g["form:nf:approved_contractor"] == ["form-approved-1-nf", "form-approved-2-nf", "form-approved-3-nf"]
    assert all(v in w.VARIANT_NAMES for labels in g.values() for v in labels)
    res = w.best_variants(ctx)
    assert res["form:nf:approved_contractor"]["best"] is None and res["email:nf:reinstatement"]["best"] is None


def test_reply_rates_compare_fact_and_no_fact(ctx):
    a = nofact_firm(ctx, 400)
    b = ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, is_corporate) "
                      "VALUES ('Facty Ltd','facty.co.uk','test','contacted','form',1)")
    for fid, ff in ((a, 1), (b, 0)):
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, fact_fallback) "
                      "VALUES (?,?,?,?,?,datetime('now','-1 day'),?)", (fid, "form", "first", "x", "sent", ff))
    ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, category, received_at) "
                  "VALUES (?,?,?,?,?,datetime('now'))", (a, "sales", "jo@nf400.co.uk", "Re: approved list", "interested"))
    r = rr.reply_rates(ctx)
    assert r["by_fact"]["form"] == {"fact": [1, 0], "nofact": [1, 1]}
    assert r["total"]["form"] == [2, 1]
    line = rr.fact_line(r)
    assert "no site fact 1 of 1 (100%)" in line and "own fact 0 of 1" in line
    assert rr.report_line(ctx).endswith(line)
    assert rr.forms_lines(ctx)[-1] == line


def test_no_fact_line_before_any_fallback_send(ctx):
    b = ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, is_corporate) "
                      "VALUES ('Facty Ltd','facty.co.uk','test','contacted','form',1)")
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) "
                  "VALUES (?,?,?,?,?,datetime('now','-1 day'))", (b, "form", "first", "x", "sent"))
    r = rr.reply_rates(ctx)
    assert rr.fact_line(r) is None and "\n" not in rr.report_line(ctx)
