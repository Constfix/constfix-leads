"""SARAH-TEACH 18 Dec (Ray 01:54: the agents learn from the WHOLE call archive): `leadbot voice.loopback --report
--archive [--since-id N]` - every scored robot call and every one of Ray's test calls in one compact, read-only digest:
FAIL tags, bug tags, naturalness and its weakest area, and the turn behind the main fault with the line before it -
no email addresses, phone numbers or names. Fake calls only."""
import json
import sys
from pathlib import Path

import pytest

from leadbot.voice import calls, loopback as lb


def _robot(ctx, transcript, scores, persona="game"):
    rdb = lb.robot_db(ctx)
    calls.ensure(rdb)
    sid = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                     "outcome) VALUES (1, ?, 'sip', 1, 'done', datetime('now'), ?, 'talked')",
                     (f"rb-arc{len(transcript)}{persona}{json.dumps(scores)[:20]}", json.dumps(transcript)))
    return rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, state, scores, spec, "
                      "sarah_call_id) VALUES ('2026-12-17 20:05:00', '2026-12-17', 'local', ?, 'piper', 'done', ?, "
                      "'{}', ?)", (persona, json.dumps(scores), sid))


TR = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
      {"who": "them", "text": "Hi, this is Mark Peters at Oakfield, call me on 07700 900123. Who did you say you were?"},
      {"who": "ai", "text": "It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two "
                            "minutes?"},
      {"who": "them", "text": "Send it to mark.peters@oakfield.co.uk then."},
      {"who": "ai", "text": "So that's mark dot peters at oakfield dot co dot uk. Is that right?"}]


def test_each_robot_call_is_one_compact_digest_with_the_turn_behind_its_fault(ctx):
    sc = {"fails": ["slow replies: 3.4, 2.7 s (> 2.5 s)", "bug repeated_line (T3): said the intro again"],
          "n": {"bugs": [{"type": "repeated_line", "turn": 3, "by": "check"}],
                "natural": {"natural": 41, "weakest": "listening", "fix": "Answer the question."}}}
    rid = _robot(ctx, TR, sc)
    rid2 = _robot(ctx, TR[:2], {"fails": [], "n": {}}, persona="busy")
    text = lb.archive_text(ctx)
    lines = text.splitlines()
    assert lines[0] == f"== voice.loopback archive: 2 scored robot calls #{rid}-#{rid2} =="
    head = [x for x in lines if x.startswith(f"#{rid} ")][0]
    assert head == (f"#{rid} 2026-12-17 20:05 game: slow replies | bugs repeated_line T3 | natural 41 listening")
    i = lines.index(head)
    assert lines[i + 1].startswith("    T2 them: Hi, this is [name] [name] at [name], call me on [number].")
    assert lines[i + 2] == ("    T3 ai  : It's Sarah from ConstFix, we're a London repairs and maintenance company. "
                            "Have you got two minutes?")
    assert f"#{rid2} 2026-12-17 20:05 busy: no FAIL" in lines
    assert "fault tags on these calls (most first): slow replies x1; bug repeated_line x1" in text
    for leak in ("Mark", "Peters", "Oakfield", "07700", "900123", "@", "mark dot peters"):
        assert leak not in text, leak


def test_the_archive_pages_by_since_id(ctx):
    ids = [_robot(ctx, TR[:1], {"fails": [], "n": {}}, persona=f"p{i}") for i in range(3)]
    text = lb.archive_text(ctx, since_id=ids[0], max_calls=2)
    assert f"(more: --since-id {ids[1] + 1})" in text and f"#{ids[2]} " not in text
    assert f"#{ids[2]} " in lb.archive_text(ctx, since_id=ids[1] + 1, max_calls=2)


def test_rays_test_calls_show_the_faults_their_transcripts_show(ctx):
    calls.ensure(ctx.db)
    close = "You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say " \
            "and we'll take you off our list. Thanks, bye."
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
          {"who": "them", "text": "Um..."},
          {"who": "ai", "text": close, "note": "interrupted close"},
          {"who": "them", "text": "Why are you telling me your email?"},
          {"who": "ai", "text": close, "note": "interrupted close"},
          {"who": "them", "text": "Again, why?"},
          {"who": "ai", "text": close, "note": "close: contact details + opt-out offer"}]
    cid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, "
                        "outcome) VALUES (1, 'ray-arc1', 'sip', 1, 'done', '2026-12-17 20:40:00', ?, 'talked')",
                        (json.dumps(tr),))
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, transcript, outcome) "
                  "VALUES (2, 'firm-arc1', 'sip', 0, 'done', '2026-12-17 20:41:00', '[]', 'talked')")
    text = lb.archive_text(ctx)
    assert "== Ray's test calls: 1 ==" in text                              # never a firm's call
    line = [x for x in text.splitlines() if x.startswith(f"#{cid} ")][0]
    assert line == f"#{cid} 2026-12-17 20:40 talked, 7 lines: close said x3; interrupted x2"
    assert "    T2 them: Um..." in text and "    T3 ai  : You can email [email], and if" in text


@pytest.mark.parametrize("raw, want", [
    ("Call me on +44 20 3290 8568 please", "Call me on [number] please"),
    ("It's jane.doe@firm.co.uk", "It's [email]"),
    ("repairs at harbour estates dot co dot uk", "[email]"),
    ("So that's mark dot peters at oakfield dot co dot uk.", "So that's [email]."),
    ("Thanks, Sarah. I'm with Kestrel Blocks in London.", "Thanks, Sarah. I'm with [name] [name] in London."),
    ("Okay. Hello, CHAS and DBS on Monday", "Okay. Hello, CHAS and DBS on Monday"),
    ("Yes, I am. I'm ConstFix's AI assistant.", "Yes, I am. I'm ConstFix's AI assistant."),   # #400: not a [name]
    ("I'm with Kestrel's office.", "I'm with [name] office."),
])
def test_scrub_keeps_no_numbers_emails_or_names(raw, want):
    assert lb.scrub(raw) == want


def test_the_diag_channel_allows_the_archive():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "updater"))
    import core
    assert core.parse_request("leadbot voice.loopback --report --archive --since-id 120\n")[0].args == [
        "voice.loopback", "--report", "--archive", "--since-id", "120"]
    for bad in ("leadbot voice.loopback --archive all", "leadbot voice.loopback --archive --since-id x"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
