"""CALL-TAGS 17 Dec (Ray approved 16:43 UK): one outcome tag per AI call - interested / call back / not interested /
wrong person / no answer / cut off - stamped at call end, shown as a coloured chip on the Calls tab (filter by tag,
one-tap change that keeps the automatic tag) and counted per tag on Home. Never a transcript, a phone number or a
person's name in what the app gets."""
import json
from datetime import timezone

import pytest

from leadbot import app_api
from leadbot.voice import calls, tags
from leadbot.webapp import app_view
from leadbot.webapp.page import JS
from tests.test_webapp import live  # noqa: F401  (fixture)


def _row(outcome="talked", them=(), ai=("Hi, it's Sarah from ConstFix.",), summary=None, **kw):
    t = []
    for i in range(max(len(them), len(ai))):
        if i < len(ai):
            t.append({"who": "ai", "text": ai[i]})
        if i < len(them):
            t.append({"who": "them", "text": them[i]})
    return {"outcome": outcome, "state": "done", "transcript": json.dumps(t),
            "summary": json.dumps(summary) if summary is not None else None, **kw}


CLOSE = "Thanks for your time. If you'd rather we didn't call again, just say and we'll take you off our list."


@pytest.mark.parametrize("row,want", [
    (_row("no_answer"), "no_answer"),
    (_row("voicemail"), "no_answer"),
    (_row("talked", answered_by="machine_end_beep"), "no_answer"),
    (_row("failed", ai=()), "no_answer"),
    (_row("opted_out", them=["We never agreed to this, take us off your list."]), "not_interested"),
    (_row(them=["Please don't call again."]), "not_interested"),                 # not 'call back'
    (_row(them=["No thanks, we've got our own contractors."], ai=["Hi", CLOSE]), "not_interested"),
    (_row(them=["We're not interested."]), "not_interested"),                    # 'interested' inside 'not interested'
    (_row(summary={"interested": "no"}, them=["Hmm."], ai=["Hi", CLOSE]), "not_interested"),
    (_row(them=["Yes please, add you to our list."]), "interested"),
    (_row(them=["Can you email me your details?"]), "interested"),
    (_row(them=["OK"], email_given="maintenance@acme.example"), "interested"),
    (_row(summary={"agreed_to_add": "yes"}, them=["Fine."]), "interested"),
    (_row(them=["Call me back next week, I'm in a meeting."]), "call_back"),
    (_row(them=["It's not a good time."]), "call_back"),
    (_row(summary={"callback_when": "tomorrow morning"}, them=["Sure."]), "call_back"),
    (_row(them=["You'd need to speak to our property manager."]), "wrong_person"),
    (_row(them=["I'm just the receptionist."]), "wrong_person"),
    (_row(summary={"referred_role": "procurement team"}, them=["Try procurement."]), "wrong_person"),
    (_row("no_conversation"), "cut_off"),                                        # answered, nothing from them
    (_row(them=["Yeah, so the thing is we"]), "cut_off"),                        # dropped before the close
    (_row(them=["Right, OK."], ai=["Hi", CLOSE]), "not_interested"),             # closed politely, no interest
    (_row(them=["Ok"], ai=["Hi", "If you'd rather we didn't call again, just say."]), "cut_off"),  # her words never count
])
def test_classify(row, want):
    assert tags.classify(row) == want


def _ended_call(ctx, company="Acme Blocks Ltd", outcome="talked", them=(), number="+442079460123", test=0,
                started=None):
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent WHERE number=?", (number,)) or ctx.db.insert(
        "INSERT INTO call_consent(number, company, who, consent_source, line, state, imported_at) "
        "VALUES (?, ?, 'Jane Doe', 'ray_list', 'landline', 'ok', datetime('now'))", (number, company))
    started = started or ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    t = [{"who": "ai", "text": "Hi"}] + [{"who": "them", "text": x} for x in them]
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, outcome, "
                         "duration_s, transcript) VALUES (?, ?, 'sip', ?, 'done', ?, ?, 40, ?)",
                         (cid, f"tok{number}{len(them)}{outcome}", test, started, outcome, json.dumps(t)))


def test_old_tables_get_the_columns_and_ended_calls_are_stamped_once(ctx):
    calls.ensure(ctx.db)
    have = {r[1] for r in ctx.db.all("PRAGMA table_info(voice_calls)")}
    assert set(tags.COLUMNS) <= have
    a = _ended_call(ctx, them=["Call me back tomorrow."])
    b = _ended_call(ctx, outcome="no_answer", number="+442079460124")
    live = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) "
                         "VALUES (1, 'tokx', 'sip', 'in_call', datetime('now'))")
    assert tags.stamp_ended(ctx.db) == 2 and tags.stamp_ended(ctx.db) == 0
    got = {r["id"]: r["auto_tag"] for r in ctx.db.all("SELECT id, auto_tag FROM voice_calls")}
    assert got[a] == "call_back" and got[b] == "no_answer" and got[live] is None   # a call in progress: no tag yet


def test_a_call_is_tagged_when_it_ends(ctx):
    from leadbot.voice.session import CallSession
    from tests.test_b4_voice import _call, load_list
    load_list(ctx)
    calls.ensure(ctx.db)
    s = CallSession(ctx, _call(ctx, "Elm Estates Ltd"), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s.opening()
    s.hear("We never agreed to this, take us off your list.")
    assert ctx.db.scalar("SELECT auto_tag FROM voice_calls WHERE id=?", (s.call_id,)) == "not_interested"


def test_rays_tag_sits_beside_the_automatic_one(ctx):
    cid = _ended_call(ctx, them=["Not interested, thanks."])
    tags.stamp_ended(ctx.db)
    assert "voice/tag" in app_api.POST_OPS and "voice/tag" in app_view.OPS_POST
    code, r = app_api.post(ctx, "voice/tag", {"id": cid, "tag": "call_back"}, {"id": 1, "first_name": "Ray"})
    assert code == 200 and r["tag"] == "call_back" and r["auto_tag"] == "not_interested" and "Call back" in r["text"]
    row = ctx.db.one("SELECT auto_tag, ray_tag, ray_tag_at FROM voice_calls WHERE id=?", (cid,))
    assert (row["auto_tag"], row["ray_tag"]) == ("not_interested", "call_back") and row["ray_tag_at"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='call_tag_changed'"))
    assert ev == {"call": cid, "from": "not_interested", "to": "call_back", "by": "Ray (1)"}
    tags.stamp(ctx.db, cid)                                       # a later re-stamp never touches Ray's tag
    assert ctx.db.scalar("SELECT ray_tag FROM voice_calls WHERE id=?", (cid,)) == "call_back"
    assert app_api.post(ctx, "voice/tag", {"id": cid, "tag": "booked"}, None)[0] == 400      # only the six
    assert app_api.post(ctx, "voice/tag", {"id": 999999, "tag": "interested"}, None)[0] == 404


def test_calls_tab_data_has_tags_and_today_counts_but_no_numbers_names_or_words(ctx):
    a = _ended_call(ctx, them=["Yes please, add you, my mobile is 07700 900123, I'm Jane."])
    _ended_call(ctx, outcome="voicemail", number="+442079460124")
    c = _ended_call(ctx, them=["Not interested."], number="+442079460125")
    _ended_call(ctx, them=["Call me back next week."], number="+442079460126",
                started="2026-01-01 10:00:00")                          # not today
    app_api.post(ctx, "voice/tag", {"id": c, "tag": "wrong_person"}, None)
    s = app_api.calls_summary(ctx)
    assert s["today_tags"] == {"interested": 1, "call_back": 0, "not_interested": 0, "wrong_person": 1,
                               "no_answer": 1, "cut_off": 0}             # Ray's tag counts where he set one
    first = next(r for r in s["recent"] if r["id"] == a)
    assert first["tag"] == "interested" and first["tag_label"] == "Interested" and first["company"] == "Acme Blocks Ltd"
    assert set(first) == {"id", "when", "test", "outcome", "words", "duration_s", "company", "tag", "tag_label",
                          "auto_tag", "ray_tag", "details"}     # FOLLOWUP: 'details emailed at 14:02' (no address)
    assert first["details"] == ""                                # no address given on this call: nothing to say
    blob = json.dumps(s)
    assert "07700" not in blob and "Jane" not in blob and "7946" not in blob and "add you" not in blob
    assert [t for t, _ in s["tags"]] == list(tags.TAGS)


def test_the_page_shows_chips_filters_one_tap_change_and_home_counts():
    for needle in ("function callList(", "function dayTags(", 'data-app="ctagf"', 'data-app="ctagpick"',
                   'data-app="ctagset"', '"voice/tag"', "dayTags(VC)", "tg-${esc(t)}"):
        assert needle in JS, needle
    assert "transcript" not in JS[JS.index("function callList("):JS.index("function dayTags(")]



def test_calls_tab_in_a_real_browser(live, ctx):
    """Chips per call, filter by tag, change a tag in two taps (auto tag kept), Home counts today's calls by tag."""
    pw = pytest.importorskip("playwright.sync_api")
    from tests.test_designer_app import _open
    base, _ = live
    a = _ended_call(ctx, company="Acme Blocks Ltd", them=["Yes please, add you."])
    b = _ended_call(ctx, company="Beta Lettings Ltd", them=["Not interested."], number="+442079460124")
    _ended_call(ctx, company="Gamma Homes Ltd", outcome="no_answer", number="+442079460125")
    p, browser, page, errors = _open(pw, base, ctx, width=360)
    try:
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".daytags .tg", timeout=15000)
        assert page.locator(".daytags").inner_text().split("\n") == ["Interested 1", "Not interested 1", "No answer 1"]
        page.click('.daytags [data-t="not_interested"]')                     # Home -> Calls, filtered
        page.wait_for_selector(f"#call-{b}", timeout=15000)
        assert page.evaluate("tab") == "calls" and page.locator(".call").count() == 1
        page.click('[data-app="ctagf"][data-t="all"]')
        assert page.locator(".call").count() == 3
        assert page.inner_text(f"#call-{a} .tg") == "Interested"
        page.click(f'#call-{b} [data-app="ctagpick"]')                       # tap the chip ...
        page.click(f'#call-{b} [data-app="ctagset"][data-t="call_back"]')    # ... pick another
        page.wait_for_selector(f"#call-{b} .tg.tg-call_back.mine", timeout=15000)
        row = ctx.db.one("SELECT auto_tag, ray_tag FROM voice_calls WHERE id=?", (b,))
        assert (row["auto_tag"], row["ray_tag"]) == ("not_interested", "call_back")
        text = page.inner_text("#main")
        assert "Yes please" not in text and "7946" not in text and "Jane" not in text   # no words, numbers or names
        assert page.evaluate("document.documentElement.scrollWidth") <= 360
        assert page.get_attribute("html", "data-theme") == "dark"
        assert not errors, errors
    finally:
        browser.close()
        p.stop()
