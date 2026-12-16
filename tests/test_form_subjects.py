"""IMP2c (16 Dec): form Subject box. 'single' (live): every form records exactly the text its Subject box gets
(forms.submit.SUBJECT) instead of an unused email subject. 'ab': balanced between Ray's subject options - only when
switched on AND the forms lane types the message's own subject (USES_MESSAGE_SUBJECT)."""
import datetime as dt

from leadbot.forms import submit as S
from leadbot.outreach_mail import writer as w


def _firm(ctx, n=0):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, channel, is_corporate) "
                        "VALUES (?, ?, ?, 'test', 'verified', 'core', 'form', 1)",
                        (f"Quill {n} Ltd", f"quill{n}.co.uk", f"https://quill{n}.co.uk/"))
    return fid


class _L:
    def __init__(self, real, over):
        self.real, self.over = real, over

    def get(self, *k, default=None):
        return self.over[k] if k in self.over else self.real(*k, default=default)


def test_default_subject_is_what_the_box_gets(ctx, monkeypatch):
    assert w.FORM_SUBJECT_DEFAULT == S.SUBJECT
    assert w._subject_set(ctx) == "ab"                          # live (lead decision 16 Dec 03:08, Ray delegated)
    assert "24/7" not in w.FORM_SUBJECTS["fs-3"] and "price" not in w.FORM_SUBJECTS["fs-3"].lower()
    monkeypatch.setattr(ctx, "limits", _L(ctx.limits.get, {("forms", "subject_set"): "single"}), raising=False)
    assert w.form_subject(ctx) == S.SUBJECT
    mid = w.write_message(ctx, _firm(ctx), "first", "form")
    assert ctx.db.scalar("SELECT subject FROM messages WHERE id=?", (mid,)) == S.SUBJECT


def test_ab_needs_the_switch_and_the_forms_lane_support(ctx, monkeypatch):
    monkeypatch.setattr(ctx, "limits", _L(ctx.limits.get, {("forms", "subject_set"): "ab"}), raising=False)
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    monkeypatch.delattr(S, "USES_MESSAGE_SUBJECT", raising=False)
    assert w.form_subject(ctx) == S.SUBJECT                     # box can't take it yet: never record a different text
    monkeypatch.setattr(S, "USES_MESSAGE_SUBJECT", True, raising=False)
    seen = []
    for i in range(6):
        mid = w.write_message(ctx, _firm(ctx, i), "first", "form")
        ctx.db.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        seen.append(ctx.db.scalar("SELECT subject FROM messages WHERE id=?", (mid,)))
    assert sorted(set(seen)) == sorted(w.FORM_SUBJECTS.values()) and all(seen.count(t) == 2 for t in set(seen))


def test_christmas_subject_is_seasonal(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2027, 3, 1, 10, 0))
    assert "fs-2" not in w.form_subject_labels(ctx)
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 24, 10, 0))
    assert "fs-2" in w.form_subject_labels(ctx)


def test_subject_stats_credit_replies_and_acks_by_subject(ctx):
    a, b = _firm(ctx, 1), _firm(ctx, 2)
    for fid, subj in ((a, w.FORM_SUBJECTS["fs-1"]), (b, w.FORM_SUBJECTS["fs-3"])):
        ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, variant, subject, body, sent_at) VALUES "
                       "(?, 'form', 'first', 'sent', 'form-pro-2', ?, 'x', datetime('now','-1 hour'))", (fid, subj))
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES "
                   "(?, 'sales@constfix.co.uk', 'jo@quill1.co.uk', 'interested', datetime('now'))", (a,))
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES "
                   "(?, 'sales@constfix.co.uk', 'noreply@quill2.co.uk', 'autoack', datetime('now'))", (b,))
    st = w.subject_stats(ctx.db.all)
    assert st[w.FORM_SUBJECTS["fs-1"]]["replied"] == 1 and st[w.FORM_SUBJECTS["fs-1"]]["positive"] == 1
    assert st[w.FORM_SUBJECTS["fs-3"]]["acks"] == 1 and st[w.FORM_SUBJECTS["fs-3"]]["replied"] == 0


def test_variant_stats_unchanged_without_column(ctx):
    assert w.variant_stats(ctx.db.all) == {}
