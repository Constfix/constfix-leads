"""FIRM-BRIEF 17 Dec (Ray 16:41 UK: "give sarah all knowledge of every company in london and around london so she has
info on every company she calls so it makes her better at sales").

A short brief per call-list firm from data we already hold (leads DB, Companies House agent counts, the fetcher's cache
of the firm's own pages, portals, supplier pages, our history), at most 80 words, no digits, no person's names; Sarah's
prompt gets it in the call's own tail with rules, and check_reply backs the rules in code. Fake data only: no
network (the top-up is tested with a fake fetcher)."""
import json
import random
import re
from datetime import datetime, timedelta, timezone

import pytest

from leadbot.voice import calls, consent, firmbrief as fb, script
from leadbot.voice.session import CACHE_SPLIT_AT, CallSession, split_system

HOME = """<html><head><title>Oakleaf Block Management</title>
<meta name="description" content="Independent, family-run block and estate management across Croydon and Sutton.">
</head><body>
<h1>Oakleaf Block Management</h1>
<p>Established 1987. We manage 23 blocks and 640 flats for RTM companies and freeholders in Croydon, Sutton and
Purley. Service charge budgets, major works and Section 20 consultations.</p>
<p>Meet John Smith, our managing director, and Jane Doe, senior property manager. Call 020 8123 4567 or email
info@oakleafblocks.co.uk.</p>
<p>We are ARMA members and regulated by RICS.</p>
<a href="/about-us">About us</a> <a href="/approved-contractors">Approved contractors</a>
<a href="https://oakleaf.fixflo.com/issue">Report a repair</a>
</body></html>"""
ABOUT = """<html><body><h1>About us</h1><p>Our team of 12 looks after leaseholders across south London. Sarah Brown
heads our accounts team.</p></body></html>"""
NAMES = ("John", "Smith", "Jane", "Doe", "Sarah Brown", "Stephen", "Example")


def _cache(ctx, url, html, final=None):
    p = ctx.fetcher._cache_path(url)
    p.write_text(json.dumps({"url": url, "final_url": final or url, "status": 200, "text": html, "blocked": False,
                             "error": None, "block_why": None}))


def _firm(ctx, name="Oakleaf Block Management Ltd", domain="oakleafblocks.co.uk", phones=('442081234567',),
          status="contacted", **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "seed", "status": status,
            "phones": json.dumps(list(phones)), **kw}
    return ctx.db.insert(f"INSERT INTO firms({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(cols.values()))


def _consent(ctx, number="+442081234567", company="Oakleaf Block Management", what="Block management",
             who="Stephen Example (property manager)", line="landline"):
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, "
                         "line, state, imported_at) VALUES (?,?,?,?,?,date('now'),?,?,datetime('now'))",
                         (number, company, what, consent.who_role(who) or None, "x", line, "ok"))


def _agent(ctx, firm_id, label="OAKLEAF BLOCK MANAGEMENT LTD", blocks=23, new_blocks=2, areas=("CR", "SM")):
    from leadbot.finder import agents
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, new_blocks, areas, firm_id) VALUES (?,?,?,?,?,?)",
                   (agents.akey(label), label, blocks, new_blocks, json.dumps(list(areas)), firm_id))


def _rich(ctx):
    fid = _firm(ctx)
    _agent(ctx, fid)
    _cache(ctx, "https://oakleafblocks.co.uk/", HOME)
    _cache(ctx, "https://oakleafblocks.co.uk/about-us", ABOUT)
    ctx.db.execute("INSERT INTO firm_portals(firm_id, portal, url, how) VALUES (?, 'fixflo', 'x', 'site')", (fid,))
    mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
                        "(?, 'form', 'first', 'hello', 'sent', ?)", (fid, (datetime.now(timezone.utc) -
                                                                        timedelta(days=12)).strftime("%Y-%m-%d")))
    ctx.db.execute("INSERT INTO replies(firm_id, message_id, mailbox, category, received_at, snippet, from_addr) "
                   "VALUES (?, ?, 'sales@', 'certs', datetime('now'), 'Hi, John here - send your certs', "
                   "'john.smith@oakleafblocks.co.uk')", (fid, mid))
    cid = _consent(ctx)
    return fid, cid


# ---------------------------------------------------------------- 1. the brief's content
def test_rich_firm_brief_from_held_data(ctx):
    fid, cid = _rich(ctx)
    row = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    rec = fb.build(ctx, row)
    b = rec["brief"]
    assert rec["firm_id"] == fid and rec["how"] == "phone"
    assert "Block management firm looking after a good few blocks" in b          # 23 blocks -> words, never a count
    assert "Croydon" in b and "Sutton" in b
    assert "taking on new blocks lately" in b
    assert "approved-contractor" in b and "Fixflo" in b
    assert "website form" in b and "asked for our certificates" in b
    assert "Best angle: leaks, damp and communal repairs" in b
    assert rec["contacted"] is True and rec["on_list"] is False
    stored = ctx.db.one("SELECT * FROM firm_briefs WHERE consent_id=?", (cid,))
    assert stored["brief"] == b and stored["firm_id"] == fid and stored["contacted"] == 1


def test_brief_has_no_names_numbers_emails_or_sources(ctx):
    _rich(ctx)
    row = ctx.db.one("SELECT * FROM call_consent")
    rec = fb.build(ctx, row)
    text = rec["brief"] + json.dumps(rec["facts"])
    for n in NAMES:
        assert n not in text                             # NDA: contact names never - nor any name on their pages
    assert not re.search(r"\d", rec["brief"])           # no counts, years, phone numbers
    assert "@" not in text and "companies house" not in text.lower()
    assert ctx.db.one("SELECT who FROM call_consent")["who"] == "property manager"


def test_brief_is_capped_at_80_words(ctx):
    facts = {"kind": "block management firm", "size": "a big portfolio of blocks", "growing": "taking on new blocks "
             "lately", "areas": ["south-east London", "Croydon", "Bromley"], "angle": "leaks, damp and communal "
             "repairs across their blocks", "services": ["estate management", "RTM and residents' companies",
                                                         "service charges", "major works", "HMOs"],
             "traits": ["family-run", "independent", "ARMA members", "their own maintenance team"],
             "supplier_page": True, "portal": "Fixflo",
             "history": {"sent": [{"channel": "form", "when": "early December"},
                                  {"channel": "email", "when": "late November"}],
                         "reply": "they said they'd keep us on file"}}
    full = fb.compose(facts, max_words=500)
    assert len(full.split()) > fb.MAX_WORDS
    b = fb.compose(facts)
    assert 0 < len(b.split()) <= fb.MAX_WORDS
    assert "Best angle" in b and "Block management firm" in b and "Our history" in b     # the most useful kept
    for n in range(10, 40, 5):
        assert len(fb.compose(facts, max_words=n).split()) <= max(n, 40)


def test_unknown_firm_gets_an_empty_brief(ctx):
    cid = _consent(ctx, number="+442079460111", company="Nobody We Know Ltd", what="")
    rec = fb.build(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))
    assert rec["brief"] == "" and rec["how"] == "none"
    ray = _consent(ctx, number="+995555000111", company="Ray (test phone)", what="test calls", line="test")
    assert fb.build(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (ray,)))["brief"] == ""


def test_match_by_domain_and_by_name(ctx):
    a = _firm(ctx, name="Birch Lettings Ltd", domain="birchlets.co.uk", phones=())
    b = _firm(ctx, name="Cedar Estates Limited", domain="cedarestates.com", phones=())
    r1 = {"id": None, "company": "birchlets.co.uk", "number": "+442070000001", "line": "landline"}
    r2 = {"id": None, "company": "Cedar Estates", "number": "+442070000002", "line": "landline"}
    assert fb.match_firm(ctx.db, r1)[0]["id"] == a and fb.match_firm(ctx.db, r1)[1] == "domain"
    assert fb.match_firm(ctx.db, r2)[0]["id"] == b and fb.match_firm(ctx.db, r2)[1] == "name"
    assert fb.match_firm(ctx.db, {"company": "Cedar", "number": None})[0] is None      # never a partial name


def test_on_their_list_and_a_stop_change_the_history(ctx):
    fid = _firm(ctx, name="Elm Lettings Ltd", domain="elmlets.co.uk", phones=('442070000009',))
    cid = _consent(ctx, number="+442070000009", company="Elm Lettings", what="Lettings")
    ctx.db.execute("INSERT INTO outcomes(firm_id, outcome) VALUES (?, 'added_to_list')", (fid,))
    rec = fb.build(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))
    assert "already on their approved contractor list" in rec["brief"] and rec["on_list"]
    assert "ask what work is coming up" in rec["brief"]
    fid2 = _firm(ctx, name="Ash Homes Ltd", domain="ashhomes.co.uk", phones=('442070000010',))
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?, 'email', 'first', "
                   "'x', 'sent', '2026-11-20')", (fid2,))
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?, 'x', 'stop', "
                   "'2026-11-21')", (fid2,))
    cid2 = _consent(ctx, number="+442070000010", company="Ash Homes", what="Lettings")
    rec2 = fb.build(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid2,)))
    assert "never mention our emails" in rec2["brief"] and rec2["contacted"] is False


# ---------------------------------------------------------------- 2. the polite top-up
class _Page:
    def __init__(self, url, text):
        self.url = self.final_url = url
        self.text, self.status, self.blocked, self.error = text, 200, False, None

    @property
    def ok(self):
        return True


def test_topup_reads_only_the_firms_own_home_and_about_page(ctx, monkeypatch):
    fid = _firm(ctx, name="Rowan Property Management Ltd", domain="rowanpm.co.uk", phones=('442070000020',))
    _consent(ctx, number="+442070000020", company="Rowan Property Management", what="Property management")
    got = []

    def get(url, use_cache=True):
        got.append(url)
        return _Page(url, HOME.replace("oakleaf", "rowanpm") if url.endswith("/") else ABOUT)
    monkeypatch.setattr(ctx.fetcher, "get", get)
    out = fb.run(ctx)
    assert out["built"] == 1 and out["topped_up"] == 1
    assert 1 <= len(got) <= 2 and all(u.startswith("https://rowanpm.co.uk/") for u in got)   # its own site only
    b = ctx.db.one("SELECT * FROM firm_briefs")
    assert b["topped_up_at"] and "Croydon" in b["brief"]
    assert not any(n in b["brief"] for n in NAMES)


def test_topup_off_and_calls_never_fetch(ctx, monkeypatch):
    _firm(ctx, name="Rowan Property Management Ltd", domain="rowanpm.co.uk", phones=('442070000020',))
    cid = _consent(ctx, number="+442070000020", company="Rowan Property Management", what="Property management")
    monkeypatch.setattr(ctx.fetcher, "get", lambda *a, **k: pytest.fail("no network while a call is placed"))
    row = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    assert "brief" in fb.for_call(ctx, row)               # built from held data only
    monkeypatch.setattr(fb, "cfg", lambda c: {**fb.DEFAULTS, "topup": False})
    ctx.db.execute("UPDATE firm_briefs SET built_at='2000-01-01 00:00:00'")
    assert fb.run(ctx)["topped_up"] == 0


def test_prebuild_job_builds_every_row_and_refreshes_weekly(ctx):
    _rich(ctx)
    _consent(ctx, number="+442079460222", company="Unknown Ltd", what="")
    ctx.db.execute("UPDATE call_consent SET state='withdrawn' WHERE company='Unknown Ltd'")
    _consent(ctx, number="+442079460333", company="Another Unknown Ltd", what="")
    assert fb.run(ctx)["built"] == 2                      # the withdrawn row is skipped
    assert fb.run(ctx)["built"] == 0                      # fresh
    ctx.db.execute("UPDATE firm_briefs SET built_at=datetime('now', '-8 days')")
    assert fb.run(ctx)["built"] == 2                      # weekly refresh
    from leadbot.main import jobs
    assert "firm_briefs" in [j.name for j in jobs()]
    from deploy.updater.core import MODULES
    assert "--sample" in MODULES["voice.firmbrief"]["flags"]


def test_report_and_sample_name_no_person(ctx):
    _rich(ctx)
    fb.run(ctx)
    rep = fb.report(ctx, 3)
    assert "Firm briefs: 1 of 1" in rep and "Oakleaf" in rep
    assert not any(n in rep for n in NAMES)
    assert not re.search(r"\+44|020 ", rep)


# ---------------------------------------------------------------- 3. the prompt and its rules
def test_prompt_block_in_the_calls_own_tail():
    brief = "- Block management firm looking after a good few blocks, mostly around Croydon.\n- Best angle: leaks."
    with_b = script.system_prompt("Oak Ltd", None, True, firm=brief)
    other = script.system_prompt("Birch Ltd", None, True, firm="- Housing association.")
    none = script.system_prompt("Oak Ltd", None, True)
    assert "What you know about this firm" in with_b and "around Croydon" in with_b
    assert with_b.index("What you know about this firm") > with_b.index(CACHE_SPLIT_AT)    # the cached part unchanged
    assert split_system(with_b)[0] == split_system(other)[0] == split_system(none)[0]
    for rule in ("I gather you look after blocks around Croydon", "never a count", "I looked you up",
                 "Never claim a relationship", "history line"):
        assert rule in with_b
    assert script.NO_FIRM in none and "What you know about this firm" not in none
    assert script.RAY_PROMPT in with_b                    # Ray's own text verbatim


@pytest.mark.parametrize("bad, why", [
    ("I looked you up and you've got loads of blocks.", "how we know"),
    ("I saw on your website that you do lettings.", "how we know"),
    ("Companies House says you look after quite a few.", "how we know"),
    ("Our records show you're in Croydon.", "how we know"),
    ("You manage 23 blocks, don't you?", "firm figure"),
    ("So twenty-three blocks around Croydon?", "firm figure"),
    ("You've been going since 1987, right?", "firm figure"),
    ("Lovely to speak to you again.", "fake familiarity"),
    ("We sent our details over a couple of weeks back.", "unbacked contact"),
    ("Did you get our email?", "unbacked contact"),
])
def test_check_reply_backs_the_rules(bad, why):
    assert script.check_reply(bad)[1] == why
    assert why in script.DROPPED


@pytest.mark.parametrize("ok", [
    "I gather you look after a good few blocks around Croydon?",
    "Do you look after blocks round Sutton as well?",
    "Once we've sent the details over, you'll have everything.",
    "Have you got two minutes?",
    "Is that for one of your properties?",
])
def test_natural_lines_still_pass(ok):
    assert script.check_reply(ok) == (ok, None)


def test_contact_line_only_when_history_shows_it():
    line = "We sent our details over through your website a little while back."
    assert script.check_reply(line)[1] == "unbacked contact"
    assert script.check_reply(line, contacted=True) == (line, None)
    assert script.check_reply("We've already worked with you on a few jobs.", contacted=True)[1] == "invented"


# ---------------------------------------------------------------- 4. the call: frozen brief, used, guarded
class _Line:
    name = "sip"

    def place(self, number, token):
        return "ref"


def test_call_freezes_the_brief_and_sarah_uses_it(ctx):
    _, cid = _rich(ctx)
    calls.ensure(ctx.db)
    row = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    res = calls.place(ctx, row, _Line(), test=True)
    call = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (res["call"],))
    frozen = json.loads(call["firm_brief"])
    assert "Croydon" in frozen["brief"] and frozen["contacted"] is True and frozen["how"] == "phone"
    seen = []

    def llm(system, user):
        seen.append(system)
        return ("I looked you up, you've got 23 blocks. I gather you look after blocks around Croydon? "
                "Who looks after your contractors?")
    s = CallSession(ctx, res["call"], llm=llm)
    assert "Croydon" in s._system() and "What you know about this firm" in s._system()
    said, _ = s.hear("Yes, go on.")
    assert "looked you up" not in said and "23" not in said
    assert "around Croydon" in said
    assert "Croydon" in seen[-1]


def test_call_without_a_brief_says_nothing_about_them(ctx):
    cid = _consent(ctx, number="+442079460444", company="Nobody We Know Ltd", what="")
    calls.ensure(ctx.db)
    res = calls.place(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)), _Line(), test=True)
    s = CallSession(ctx, res["call"], llm=lambda a, b: "We sent you our details last week. Have you got two "
                                                       "minutes?")
    assert script.NO_FIRM in s._system()
    said, _ = s.hear("Hello?")
    assert "sent you our details" not in said


def test_a_broken_brief_never_stops_a_call(ctx, monkeypatch):
    cid = _consent(ctx, number="+442079460555", company="Oak Ltd", what="")
    calls.ensure(ctx.db)
    monkeypatch.setattr(fb, "build", lambda *a, **k: 1 / 0)
    res = calls.place(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)), _Line(), test=True)
    assert res["placed"] and ctx.db.one("SELECT firm_brief FROM voice_calls")["firm_brief"] is None


# ---------------------------------------------------------------- 5. robot calls get a matching fake firm
def test_robot_persona_and_sarah_share_one_fake_firm():
    from leadbot.voice import loopback, robot_personas as rp
    rng = random.Random(7)
    card = rp.make_card("busy_block_manager", rng)
    spec = {"card": card, "seed": 1234, "mood": card["mood"]}
    f1, f2 = fb.robot_facts(spec), fb.robot_facts(spec)
    assert f1 == f2 and f1["how"] == "robot" and f1["firm_id"] is None
    brief = fb.robot_brief(f1)
    assert brief["brief"] and len(brief["brief"].split()) <= fb.MAX_WORDS and not re.search(r"\d", brief["brief"])
    persona = loopback.persona_for({"persona": "game"}, spec)
    prompt = rp.system_prompt(persona["card"])
    assert "YOUR FIRM (true)" in prompt and f1["areas"][0] in prompt
    assert "deception" in prompt and "quotes a number about you" in prompt
    scripted = fb.robot_brief(fb.robot_facts({}))
    assert "Croydon" in scripted["brief"] and scripted["contacted"] is True


@pytest.mark.parametrize("ours", [
    "We've been trading since 2020.",
    "We've got around thirty people of our own and eight vans.",
    "We've done over thirty thousand jobs since we started.",
])
def test_constfix_own_figures_still_pass(ours):
    assert script.check_reply(ours, facts=True) == (ours, None)


def test_the_company_facts_lines_pass_the_brief_guards():
    for line in script.COMPANY_FACTS.values():
        for snt in re.split(r"(?<=[.!?])\s+", line):
            assert script.check_reply(snt, facts=True)[1] not in script.DROPPED, snt


def test_an_earlier_calls_tag_goes_into_the_history(ctx):
    _, cid = _rich(ctx)
    calls.ensure(ctx.db)
    from leadbot.voice import tags
    tags.ensure(ctx.db)
    ctx.db.execute("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, outcome, auto_tag, "
                   "ray_tag) VALUES (?, 't1', 'sip', 0, 'done', datetime('now'), 'talked', 'not_interested', "
                   "'call_back')", (cid,))
    rec = fb.build(ctx, ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))
    assert "asked us to try another time" in rec["brief"]                 # Ray's tag wins over the automatic one
    assert len(rec["brief"].split()) <= fb.MAX_WORDS
