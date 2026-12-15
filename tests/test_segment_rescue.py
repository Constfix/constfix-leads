"""IMP1 (16 Dec): an AI segment error is logged and retried (never a 'no target segment fit' reject), and the firms
rejected that way while the AI was failing (15 Dec) go back to the checker once, 500 a day."""
import datetime as dt
import json

import pytest

from deploy.updater import core
from leadbot.checker import check, check_firm, segment_rescue as sr
from leadbot.llm import LLMError
from tests.test_fact_fallback import CONTACT_FORM, DOM, add, row, web  # noqa: F401  fixtures

# a site the keyword rules can't place (no lettings / block / management words)
PLAIN = """<html><head><title>Quill Group</title></head><body><nav><a href="/contact-us">Contact</a></nav>
<h1>Welcome to Quill Group</h1><p>We look after our clients' homes across London.</p>
<footer><p>Quill Block Management Ltd. Registered in England and Wales No. 07654321. Office: 10 Mare Street,
London E8 1AA.</p></footer></body></html>"""


class BrokenLLM:
    available = True

    def json(self, system, user, **kw):
        raise LLMError("no JSON in answer (stop=max_tokens, 600 chars, limit 150)")


class NoneLLM:
    available = True

    def json(self, system, user, **kw):
        return {"segment": "none", "firm_type": "", "repair_contractor": False}


def test_ai_error_is_logged_and_retried_not_rejected_as_no_fit(ctx, web):
    ctx.llm = BrokenLLM()
    web["sites"][DOM] = {"/": PLAIN, "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    f = row(ctx, fid)
    assert f["reject_reason"] == check.SEGMENT_AI_FAILED and check.RETRYABLE.search(f["reject_reason"])
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='segment_llm_error' AND firm_id=?", (fid,)))
    assert "max_tokens" in ev["error"]


def test_a_real_ai_none_is_still_a_no_fit_reject(ctx, web):
    ctx.llm = NoneLLM()
    web["sites"][DOM] = {"/": PLAIN, "/contact-us": CONTACT_FORM}
    fid = add(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith("no target segment fit")
    data = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='rejected' AND firm_id=?", (fid,)))
    assert data["segment_by"] == "ai: none"


def _rejected(ctx, name, when, score=0, reason="no target segment fit (site doesn't show a target type)"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at) VALUES "
                        "(?, ?, 'https://x.co.uk/', 'ch_bulk', 'rejected', ?, ?)",
                        (name, name.lower().replace(" ", "") + ".co.uk", reason, when))
    ctx.db.log_event("rejected", fid, "checker", {"segment_score": score, "reason": reason})
    return fid


@pytest.fixture
def rejects(ctx):
    return {
        "ai": _rejected(ctx, "Ai Lost Ltd", "2026-12-15 14:00:00"),
        "ai2": _rejected(ctx, "Ai Lost Two Ltd", "2026-12-15 21:00:00"),
        "rules": _rejected(ctx, "Rules Saw Ltd", "2026-12-15 14:00:00", score=7),
        "after": _rejected(ctx, "After Fix Ltd", "2026-12-15 23:30:00"),
        "old": _rejected(ctx, "Old Ltd", "2026-11-01 10:00:00"),
        "other": _rejected(ctx, "Pecr Ltd", "2026-12-15 14:00:00", reason="not confirmed corporate (PECR)"),
    }


def status(ctx, fid):
    return ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,))


def test_candidates_are_only_the_ai_decided_rejects_from_the_broken_window(ctx, rejects):
    ids = {c["id"] for c in sr.candidates(ctx)}
    assert ids == {rejects["ai"], rejects["ai2"]}


def test_dry_run_changes_nothing_and_apply_requeues_once(ctx, rejects):
    res = sr.requeue(ctx)
    assert res["candidates"] == 2 and res["requeued"] == 0 and status(ctx, rejects["ai"]) == "rejected"
    res = sr.requeue(ctx, apply=True)
    assert res["requeued"] == 2 and status(ctx, rejects["ai"]) == "found"
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id=?", (rejects["ai"],))    # rejected again
    assert sr.candidates(ctx) == []                                                      # never twice


def test_daily_trickle(ctx, rejects, monkeypatch):
    monkeypatch.setattr(sr, "DAILY_LIMIT", 1)
    day = [dt.datetime(2026, 12, 16, 3, 0)]
    monkeypatch.setattr(ctx, "now", lambda: day[0], raising=False)
    first = sr.daily(ctx)
    assert first["requeued"] == 1 and first["left"] == 1
    assert sr.daily(ctx) is None                                  # same day: nothing more
    day[0] = dt.datetime(2026, 12, 17, 2, 30)
    assert sr.daily(ctx)["requeued"] == 1
    day[0] = dt.datetime(2026, 12, 18, 2, 30)
    assert sr.daily(ctx) is None                                  # finished


def test_cli_dry_run_and_allowlist(ctx, rejects, monkeypatch, capsys):
    import leadbot.context as c
    monkeypatch.setattr(c, "build_context", lambda: ctx)
    sr.main([])
    out = json.loads(capsys.readouterr().out)
    assert out["candidates"] == 2 and out["apply"] is False and status(ctx, rejects["ai"]) == "rejected"
    assert core.parse_request("leadbot checker.segment_rescue --limit 50\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.segment_rescue --apply\n")
