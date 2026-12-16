"""SUPPLY1 16 Dec: firms rejected 'no usable form without CAPTCHA, no email' BEFORE the form-finder fixes (release
0625 / 0654, live 02:55 UTC) go back to the checker once - the supply autopilot's LOOSENED mechanism (best first,
40 a run / 400 a day, once per firm, logged, reversible). CAPTCHA forms and 'no sales approaches' sites stay out."""
import json
from datetime import datetime

from leadbot import supply as S
from leadbot.context import UK

BARE = "no usable form without CAPTCHA, no email"


def _put(ctx, name, reason=BARE, checked="2026-12-16 01:00:00", score=1.0):
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, reject_reason, checked_at, score) "
                   "VALUES (?,?,?,?,?,?,?,?)", (name, f"{name}.co.uk", f"https://{name}.co.uk/", "ch_bulk",
                                                "rejected", reason, checked, score))
    return ctx.db.scalar("SELECT MAX(id) FROM firms")


def test_no_form_rejects_before_the_finder_fixes_are_checked_once_more(ctx, monkeypatch):
    ctx.now = lambda: datetime(2026, 12, 16, 12, 0, tzinfo=UK)
    # this entry's own scope; BLOCKB's 'pecr_all_16dec' (every PECR reject once) has its own tests
    monkeypatch.setattr(S, "LOOSENED", tuple(x for x in S.LOOSENED if x["name"] != "pecr_all_16dec"))
    bare = _put(ctx, "bare", score=2.0)
    found = _put(ctx, "nocontact", reason=BARE + " (no contact form found)")
    careers = _put(ctx, "careers", reason=BARE + " (only a careers form)", score=0.5)
    captcha = _put(ctx, "captcha", reason=BARE + " (form has a CAPTCHA: browser, recaptcha)", score=3.0)
    nosales = _put(ctx, "nosales", reason=BARE + " (site says no sales approaches)")
    after = _put(ctx, "after", checked="2026-12-16 03:10:00", score=5.0)      # judged by the new finder already
    other = _put(ctx, "other", reason="not confirmed corporate (PECR)")
    e = next(x for x in S.LOOSENED if x["name"] == "form_finder_16dec")
    assert [r["id"] for r in S.loosened_candidates(ctx, e, 50)] == [bare, found, careers]
    n = S.recheck_loosened(ctx, limit=50)
    assert n >= 3
    st = {r["id"]: r["status"] for r in ctx.db.all("SELECT id, status FROM firms WHERE id IN (?,?,?,?,?,?,?)",
                                                     (bare, found, careers, captcha, nosales, after, other))}
    assert [st[i] for i in (bare, found, careers)] == ["found"] * 3
    assert [st[i] for i in (captcha, nosales, after, other)] == ["rejected"] * 4
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='loosened_recheck' AND firm_id=?", (bare,)))
    assert ev["entry"] == "form_finder_16dec" and ev["was_reason"] == BARE
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id IN (?,?,?)", (bare, found, careers))
    assert S.loosened_candidates(ctx, e, 50) == []                            # once per firm
