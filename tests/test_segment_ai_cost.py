"""IMP3b (16 Dec, AI cost): the paid segment AI call only when the free rules can't tell, AFTER area / PECR /
still-alive (a firm those reject never costs a call), on at most 2,000 characters (headline + about/services first),
and remembered per website for 90 days."""
import json
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401
from leadbot.checker import apis, check as C, check_firm, fixflags
from leadbot.checker.site import Site, SitePage
from leadbot.http import PoliteFetcher

DOM = "acmehq.co.uk"
NAME = "Acme Partners"
# nothing the free segment rules recognise (no letting / block / property-management words)
HOME = """<html><head><title>{name} | Welcome</title></head>
<body><nav><a href="/contact-us">Contact</a> <a href="/about-us">About</a></nav><h1>Welcome to {name}</h1>
<p>We help our clients with their buildings every day.</p>
<footer><p>{name} Ltd. Registered in England and Wales No. 07654321. Office: 10 Mare Street, {pc}.</p></footer>
</body></html>"""
ABOUT = "<html><body><h1>About us</h1><p>We look after residential buildings for owners.</p></body></html>"
FORM = """<html><body><h2>Contact us</h2><form action="/send" method="post"><input name="name">
<textarea name="message"></textarea><button>Send</button></form></body></html>"""
CH = {"company_name": "ACME PARTNERS LTD", "company_number": "07654321", "company_status": "active", "type": "ltd",
      "registered_office_address": {"postal_code": "E8 1AA"}}


class LLM:
    available = True

    def __init__(self, segment="core"):
        self.calls, self.inputs, self.segment = [], [], segment

    def json(self, system, user, **kw):
        self.calls.append(kw.get("purpose"))
        self.inputs.append(user)
        if kw.get("purpose") == "checker:segment":
            return {"segment": self.segment, "firm_type": "managing agent", "repair_contractor": False}
        return {"fact": ""}


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"pc": "London E8 1AA", "ch": {"07654321": CH}}

    def handler(req):
        host, path = req.url.host, req.url.path
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": []})
        pages = {"/": HOME.format(name=NAME, pc=state["pc"]), "/about-us": ABOUT, "/contact-us": FORM}
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)
    return state


def add(ctx, dom=DOM, name=NAME):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source) VALUES (?, ?, ?, 'test')",
                         (name, dom, f"https://{dom}/"))


def seg_calls(llm):
    return llm.calls.count("checker:segment")


def test_out_of_area_firm_never_costs_a_segment_call(ctx, web):
    ctx.llm = LLM()
    web["pc"] = "Leeds LS1 1AA"
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,)).startswith(("outside area", "area unknown"))
    assert seg_calls(ctx.llm) == 0


def test_not_corporate_firm_never_costs_a_segment_call(ctx, web):
    ctx.llm = LLM()
    web["ch"] = {}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    reason = ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,))
    assert "segment" not in reason and seg_calls(ctx.llm) == 0, reason


def test_firm_that_passes_the_free_checks_gets_one_call_and_the_verdict_is_used(ctx, web):
    ctx.llm = LLM()
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert seg_calls(ctx.llm) == 1
    f = ctx.db.one("SELECT segment, firm_type FROM firms WHERE id=?", (fid,))
    assert f["segment"] == "core"
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert ev["segment_from"] == "ai"


def test_ai_says_no_target_type_still_rejects(ctx, web):
    ctx.llm = LLM(segment="none")
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,)).startswith("no target segment fit")
    assert seg_calls(ctx.llm) == 1


def test_verdict_is_remembered_per_website(ctx, web):
    ctx.llm = LLM()
    assert check_firm(ctx, add(ctx)) == "verified"
    ctx.db.execute("UPDATE firms SET status='found'")                     # a re-check (rotation, rescue, requeue)
    fid = ctx.db.scalar("SELECT id FROM firms")
    assert check_firm(ctx, fid) == "verified"
    assert seg_calls(ctx.llm) == 1                                         # second check: from the cache
    hits = [json.loads(r["data"])["cached"] for r in ctx.db.all("SELECT data FROM events WHERE type='segment_ai'")]
    assert hits == [False, True]


def test_switch_off_keeps_the_old_order(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "segment_ai_last", False)
    ctx.llm = LLM()
    web["pc"] = "Leeds LS1 1AA"
    assert check_firm(ctx, add(ctx)) == "rejected"
    assert seg_calls(ctx.llm) == 1                                         # old behaviour: asked before the area


def test_segment_text_is_half_and_puts_the_telling_pages_first():
    pages = [SitePage(url="https://x.co.uk/", kind="home", text="HOME " + "h" * 600, blocks=[]),
             SitePage(url="https://x.co.uk/contact-us", kind="contact", text="CONTACT " + "c" * 3000, blocks=[]),
             SitePage(url="https://x.co.uk/news", kind="other", text="NEWS " + "n" * 3000, blocks=[]),
             SitePage(url="https://x.co.uk/our-services", kind="other", text="SERVICES " + "s" * 3000, blocks=[])]
    t = C.segment_text(Site(domain="x.co.uk", pages=pages))
    assert len(t) <= C.SEG_AI_TEXT
    assert t.startswith("HOME") and "SERVICES" in t and t.index("SERVICES") < (t.index("NEWS") if "NEWS" in t else 10**9)
    assert "CONTACT" not in t


def test_ai_error_after_the_free_checks_is_retried_and_not_cached(ctx, web):
    class Broken(LLM):
        def json(self, system, user, **kw):
            self.calls.append(kw.get("purpose"))
            raise RuntimeError("no JSON in answer (stop=max_tokens)")
    ctx.llm = Broken()
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    reason = ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,))
    assert reason == C.SEGMENT_AI_FAILED and C.RETRYABLE.search(reason)
    assert ctx.db.kv_get(f"segai:{DOM}") is None                 # an error is never remembered as a verdict


# ---------------------------------------------------------------- the no-property-words gate (shadow -> on)
NOWORDS_HOME = """<html><head><title>{name}</title></head><body><h1>{name}</h1><p>Bespoke software and design studio.</p>
<footer><p>{name} Ltd. Registered in England and Wales No. 07654321. Office: 10 Mare Street, London E8 1AA.</p></footer>
</body></html>"""


def test_property_words_cover_every_segment_world():
    for t in ("We manage blocks of flats", "letting agent", "fire risk assessments", "EICR testing",
              "kitchen installer", "serviced accommodation", "loss adjusters", "restoration after a flood",
              "HMO management", "leak detection", "damp and mould surveys", "student accommodation"):
        assert C.PROPERTY_WORDS.search(t), t
    assert not C.PROPERTY_WORDS.search("Bespoke software and design studio. Contact us.")


def test_gate_shadows_then_switches_on_with_evidence(ctx, web, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "HOME", NOWORDS_HOME)
    monkeypatch.setattr(sys.modules[__name__], "ABOUT", "<html><body><h1>About</h1><p>A small design studio.</p></body></html>")
    ctx.llm = LLM(segment="none")
    assert C._gate_state(ctx) == "shadow"
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected" and seg_calls(ctx.llm) == 1          # shadow: still asks
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='segment_gate'"))
    assert ev["ai_segment"] is None
    for i in range(C.GATE_MIN_SAMPLES):                                             # enough evidence: all 'none'
        ctx.db.log_event("segment_gate", None, "checker", {"ai_segment": None})
    assert C._gate_state(ctx) == "on" and ctx.db.kv_get("segment_gate_on") == "1"
    fid2 = add(ctx, dom="other-studio.co.uk", name="Other Studio")
    assert check_firm(ctx, fid2) == "rejected" and seg_calls(ctx.llm) == 1          # gated: no new paid call
    assert ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid2,)).startswith("no target segment fit")


def test_gate_stays_shadow_when_the_ai_finds_targets(ctx):
    for i in range(C.GATE_MIN_SAMPLES):
        ctx.db.log_event("segment_gate", None, "checker", {"ai_segment": "core" if i % 10 == 0 else None})
    assert C._gate_state(ctx) == "shadow"                                           # 10% targets: keep asking


def test_sites_with_property_words_are_never_gated(ctx, web):
    ctx.db.kv_set("segment_gate_on", "1")
    ctx.llm = LLM()
    assert check_firm(ctx, add(ctx)) == "verified" and seg_calls(ctx.llm) == 1     # 'buildings' etc: still asked
