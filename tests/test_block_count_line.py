"""Ray (16 Dec 03:25): the Companies House block-count line after the "I'm Ray, Manager at ConstFix Ltd, ..." intro,
in the email lane's first email and Ray's 'pro' first forms - only for 3+ active block companies, "more than 50" over
50, only when it fits the word limit (never instead of one of Ray's sentences), flagged messages.personal_line=1."""
import datetime as dt

import pytest

from leadbot.facts import SIGNATURE, check_form_message, check_text
from leadbot.outreach_mail import writer as w

pytestmark = [pytest.mark.email_live, pytest.mark.pro_messages, pytest.mark.quotes_off]
LINE12 = ("Companies House lists 12 residents' block companies with you as managing agent, and we cover London and "
          "the towns within about an hour of it.")


def _firm(ctx, channel="form", big=None, name="Quillbrook Block Management Ltd", domain="quillbrookblocks.test"):
    fid = ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, "
        "form_url, score, big_blocks) VALUES (?,?,?,'test','verified','core','block manager',?,1,?,0.8,?)",
        (name, domain, f"https://{domain}/", channel, f"https://{domain}/contact", big))
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, verify_status, source_url, source_kind, "
                  "published_on_own_site, mx_ok) VALUES (?,?,1,NULL,?,'own_site',1,1)",
                  (fid, f"info@{domain}", f"https://{domain}/contact"))
    return fid


def _blocks(ctx, fid, n, linked=True, name="Quillbrook Block Management Ltd"):
    from leadbot.finder.agents import akey, ensure_table
    ensure_table(ctx)
    ctx.db.execute("INSERT OR REPLACE INTO ch_agents(key, label, blocks, state, firm_id) VALUES (?,?,?,?,?)",
                   (akey(name.upper()), name.upper(), n, "done", fid if linked else None))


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
    _blocks(ctx, fid, 12)
    assert w.block_count_line(ctx, _row(ctx, fid)) == LINE12
    assert ctx.limits.get("contact_rules", "block_count_line") is True
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: False if k == ("contact_rules", "block_count_line")
                        else real(self, *k, default=default))
    assert w.block_count_line(ctx, _row(ctx, fid)) is None


def test_forms_keep_rays_sentences_and_the_word_limit(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    fid = _firm(ctx)
    _blocks(ctx, fid, 12)
    seen = set()
    for _ in range(6):                                                           # today's limit: the line doesn't fit
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "form"),))
        assert m["status"] == "drafted", m["blocked_reason"]
        p1, p2 = w.FORM_PRO_VARIANTS[m["variant"]]
        assert m["body"] == w._fit(None, p1, p2, "form") and m["personal_line"] == 0
        assert w.words_before_signoff(m["body"]) <= w.FORM_MAX_WORDS
        seen.add(m["variant"])
    assert seen == set(w.FORM_PRO_VARIANTS)
    monkeypatch.setattr(w, "FORM_MAX_WORDS", 115)                                # room for it: straight after the intro
    for label, (p1, p2) in w.FORM_PRO_VARIANTS.items():
        body = w.with_block_line(None, p1, p2, "form", LINE12, w.FORM_MAX_WORDS)
        assert body.startswith(f"Hello,\n\n{p1} {LINE12}\n\n{p2}")
        assert check_form_message(body).ok, (label, check_form_message(body).problems)
        assert w.words_before_signoff(body) <= 115
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "form"),))
    assert m["status"] == "drafted", m["blocked_reason"]
    assert LINE12 in m["body"] and m["personal_line"] == 1


def test_email_lane_gets_the_line_when_it_fits_and_still_passes_the_checker(ctx, monkeypatch):
    fid = _firm(ctx, channel="email", big=121)
    _blocks(ctx, fid, 121)
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "email"),))
    assert m["status"] == "drafted" and m["personal_line"] == 0                 # 120 words today: left out
    assert "Companies House" not in m["body"] and "for the blocks you manage?" in m["body"]
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: 150 if k == ("email", "max_body_words")
                        else real(self, *k, default=default))
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "email"),))
    assert m["status"] == "drafted", m["blocked_reason"]
    more = LINE12.replace("12", "more than 50")
    assert m["personal_line"] == 1 and f"working with managing agents across London and the towns within about an " \
        f"hour of it. {more}\n\nWe handle" in m["body"]
    assert m["body"].rstrip().endswith(SIGNATURE) and "http" not in m["body"] and "£" not in m["body"]
    assert check_text(m["body"], m["subject"], max_words=150).ok
    small = _firm(ctx, channel="email", big=121, name="Axeford Block Management Ltd", domain="axefordblocks.test")
    _blocks(ctx, small, 2, name="Axeford Block Management Ltd")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, small, "first", "email"),))
    assert m["personal_line"] == 0 and "Companies House" not in m["body"]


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
