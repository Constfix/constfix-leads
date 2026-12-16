"""Ray (16 Dec 03:25) / coordinator: the Companies House block-count line after the "I'm Ray, Manager at ConstFix Ltd,
..." intro, in the email lane's first email and Ray's 'pro' first forms - only for 3+ active block companies, "more
than 50" over 50. Messages with it may run to 105 words (forms) / 135 (emails); without it the old 90 / 120 hold.
Never instead of one of Ray's sentences; flagged messages.personal_line=1."""
import datetime as dt

import pytest

from leadbot.facts import SIGNATURE, check_form_message, check_text
from leadbot.outreach_mail import writer as w

pytestmark = [pytest.mark.email_live, pytest.mark.pro_messages, pytest.mark.quotes_off]
LINE12 = "Companies House lists 12 residents' block companies with you as managing agent."


def _firm(ctx, channel="form", big=None, name="Quillbrook Block Management Ltd", domain="quillbrookblocks.test"):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, "
        "form_url, score, big_blocks) VALUES (?,?,?,'test','verified','core','block manager',?,1,?,0.8,?)",
        (name, domain, f"https://{domain}/", channel, f"https://{domain}/contact", big))
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, verify_status, source_url, source_kind, "
                  "published_on_own_site, mx_ok) VALUES (?,?,1,NULL,?,'own_site',1,1)",
                  (fid, f"info@{domain}", f"https://{domain}/contact"))
    return fid


def _blocks(ctx, fid, n, linked=True, name="Quillbrook Block Management Ltd", how="company number (check)"):
    """The agent row; linked=True: linked as the checker's strict matcher links it (lead 16 Dec: only a STRICT link
    states a number - how='name_only' is the agents job's old name link, which never does)."""
    from leadbot.finder.agents import akey, ensure_table
    ensure_table(ctx)
    ctx.db.execute("INSERT OR REPLACE INTO ch_agents(key, label, blocks, state, firm_id, link_how) VALUES (?,?,?,?,?,?)",
                   (akey(name.upper()), name.upper(), n, "done", fid if linked else None, how if linked else None))


def _row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_line_only_from_three_and_more_than_fifty_over_fifty(ctx):
    fid = _firm(ctx)
    assert w.block_count_line(ctx, _row(ctx, fid)) is None                       # nothing at Companies House
    for n, want in ((2, None), (3, LINE12.replace("12", "3")), (12, LINE12), (50, LINE12.replace("12", "50")),
                    (51, LINE12.replace("12", "more than 50")), (120, LINE12.replace("12", "more than 50"))):
        _blocks(ctx, fid, n)
        assert w.block_count_line(ctx, _row(ctx, fid)) == want, n
    line = w.block_count_line(ctx, _row(ctx, fid))
    assert "already working" not in line and "Quillbrook" not in line


def test_line_needs_the_firm_link_and_the_switch(ctx, monkeypatch):
    fid = _firm(ctx)
    _blocks(ctx, fid, 12, linked=False)                                          # a name match is not enough to say it
    assert w.block_count_line(ctx, _row(ctx, fid)) is None
    for weak in ("name_only", "unproved", "relink: exact name", None):          # linked, but not by strict proof
        _blocks(ctx, fid, 12, how=weak)
        assert w.block_count_line(ctx, _row(ctx, fid)) is None, weak
    _blocks(ctx, fid, 12)
    assert w.block_count_line(ctx, _row(ctx, fid)) == LINE12
    assert ctx.limits.get("contact_rules", "block_count_line") is True
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: False if k == ("contact_rules", "block_count_line")
                        else real(self, *k, default=default))
    assert w.block_count_line(ctx, _row(ctx, fid)) is None


def test_forms_carry_the_line_within_105_words_and_keep_90_without_it(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    assert (w.FORM_MAX_WORDS, w.FORM_MAX_WORDS_WITH_LINE) == (90, 105)
    more = LINE12.replace("12", "more than 50")
    for label, (p1, p2) in w.FORM_PRO_VARIANTS.items():
        base = w._fit(None, p1, p2, "form")
        assert w.words_before_signoff(base) <= 90 and check_form_message(base).ok          # Ray's messages: 90 still
        for line in (LINE12, more):                                                      # the line fits all three
            body = w.with_block_line(None, p1, p2, "form", line, w.FORM_MAX_WORDS_WITH_LINE)
            assert body.startswith(f"Hello,\n\n{p1} {line}\n\n{p2}"), label
            assert check_form_message(body).ok, (label, check_form_message(body).problems)
            assert w.words_before_signoff(body) <= 105
        assert w.with_block_line(None, p1, p2, "form", more, 90) == base                  # no room: left out
    fid = _firm(ctx)
    _blocks(ctx, fid, 12)
    seen = set()
    for _ in range(6):
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "form"),))
        assert m["status"] == "drafted", m["blocked_reason"]
        p1, p2 = w.FORM_PRO_VARIANTS[m["variant"]]
        assert m["body"] == w.with_block_line(None, p1, p2, "form", LINE12, 105) and m["personal_line"] == 1
        seen.add(m["variant"])
    assert seen == set(w.FORM_PRO_VARIANTS)
    other = _firm(ctx, name="Axeford Block Management Ltd", domain="axefordblocks.test")
    _blocks(ctx, other, 2, name="Axeford Block Management Ltd")                         # 2 blocks: no line, 90 words
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, other, "first", "form"),))
    assert m["status"] == "drafted" and m["personal_line"] == 0 and "Companies House" not in m["body"]
    assert w.words_before_signoff(m["body"]) <= 90


def test_email_lane_carries_the_line_within_135_words(ctx):
    assert (ctx.limits.get("email", "max_body_words"), w.email_line_limit(ctx)) == (120, 135)
    fid = _firm(ctx, channel="email", big=121)
    _blocks(ctx, fid, 121)
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "email"),))
    assert m["status"] == "drafted", m["blocked_reason"]
    more = LINE12.replace("12", "more than 50")
    assert m["personal_line"] == 1 and ("working with managing agents across London and the towns within about an "
                                        f"hour of it. {more}\n\nWe handle") in m["body"]
    assert m["body"].rstrip().endswith(SIGNATURE) and "http" not in m["body"] and "£" not in m["body"]
    assert 120 < w.words_before_signoff(m["body"]) <= 135
    assert check_text(m["body"], m["subject"], max_words=135).ok
    small = _firm(ctx, channel="email", big=121, name="Axeford Block Management Ltd", domain="axefordblocks.test")
    _blocks(ctx, small, 2, name="Axeford Block Management Ltd")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, small, "first", "email"),))
    assert m["status"] == "drafted" and m["personal_line"] == 0 and "Companies House" not in m["body"]
    assert w.words_before_signoff(m["body"]) <= 120 and check_text(m["body"], m["subject"], max_words=120).ok


def test_the_extra_room_is_only_for_the_line(ctx, monkeypatch):
    """A body over 90 / 120 words without the line is still blocked; the with-line limits don't leak."""
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    long_p2 = w.FORM_PRO_VARIANTS["form-pro-1"][1] + " We are happy to help with any repairs your residents report."
    monkeypatch.setitem(w.FORM_PRO_VARIANTS, "form-pro-1", (w.FORM_PRO_VARIANTS["form-pro-1"][0], long_p2))
    monkeypatch.setattr(w, "pro_labels", lambda c: ["form-pro-1"])
    assert 90 < w.words_before_signoff(w._fit(None, *w.FORM_PRO_VARIANTS["form-pro-1"], "form")) <= 105
    fid = _firm(ctx)
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "form"),))
    assert m["personal_line"] == 0 and m["status"] == "blocked" and "over 90 words" in m["blocked_reason"]


def test_wording_card_shows_with_and_without(ctx):
    a, b = _firm(ctx), _firm(ctx, name="Axeford Block Management Ltd", domain="axefordblocks.test")
    for fid, personal in ((a, 1), (b, 0)):
        ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, variant, body_variant, body, sent_at, "
                       "personal_line) VALUES (?, 'form', 'first', 'sent', 'form-pro-2', 'form-pro-2', 'x', "
                       "'2026-12-16 10:00:00', ?)", (fid, personal))
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?, 'sales', 'interested', '2026-12-16 12:00:00')",
                   (a,))
    st = w.personal_line_stats(ctx.db.all)
    assert st["form:with"]["sent"] == 1 and st["form:with"]["replied"] == 1 and st["form:without"]["replied"] == 0
    from leadbot.webapp import data
    from tests.test_webapp import limits
    c = data.connect_ro(ctx.settings.db_path)
    groups = data.messages(c, limits(ctx), dt.datetime(2026, 12, 16, 13, 0, tzinfo=data.UK), False)["groups"]
    g = next(g for g in groups if g["group"].startswith("Companies House line"))
    rows = {r["variant"]: r for r in g["variants"]}
    assert (rows["form:with"]["replied"], rows["form:without"]["sent"]) == (1, 1) and g["live"] is True
