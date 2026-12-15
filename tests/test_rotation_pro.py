"""IMP2 (16 Dec): the 2-week rotation in Ray's professional style. OFF until Ray approves (forms.rotation_set 'old')."""
import datetime as dt

from leadbot.facts import MAY_NAME_CLIENTS, check_form_message
from leadbot.outreach_mail import writer as w


def _firm(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, channel, is_corporate) "
                        "VALUES ('Quill Block Management', 'quillblocks.co.uk', 'https://quillblocks.co.uk/', 'test', "
                        "'verified', 'core', 'form', 1)")
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_off_by_default_in_the_live_config(ctx):
    assert w._rotation_set(ctx) == "old"
    label, _ = w.rotation_pick(ctx, _firm(ctx), None, "a couple of weeks ago")
    assert label in w.ROTATION_VARIANTS


def test_every_pro_rotation_message_is_honest_and_passes():
    for label, (p1, p2) in w.ROTATION_PRO_VARIANTS.items():
        body = w._fit(None, p1.format(when="a couple of weeks ago"), p2.format(when="a couple of weeks ago"), "form")
        assert check_form_message(body).ok, (label, check_form_message(body).problems)
        assert body.startswith("Hello,\n\nI'm Ray, Manager at ConstFix Ltd") and "{" not in body
        assert "a couple of weeks ago" in body                                   # honest: we wrote before
        assert "£" not in body and "120" not in body and "I saw that" not in body
        assert not any(c in body for c in MAY_NAME_CLIENTS), label              # no client names in Ray's style
        assert body.endswith(w.FORM_SIGN) and w.words_before_signoff(body) <= w.FORM_MAX_WORDS


def test_pro_rotation_when_switched_on_never_repeats_and_is_seasonal(ctx, monkeypatch):
    monkeypatch.setattr(w, "_rotation_set", lambda c: "pro")
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 22, 10, 0))
    f = _firm(ctx)
    prev = None
    for _ in range(6):
        label, body = w.rotation_pick(ctx, f, None, "a couple of weeks ago")
        assert label.startswith("rot-pro-") and label != prev
        ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, variant, body) VALUES (?, 'form', "
                       "'rotation', 'sent', ?, ?)", (f["id"], label, body))
        prev = label
    assert "rot-pro-2" in w.rotation_pro_labels(ctx)
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2027, 1, 10, 10, 0))
    assert "rot-pro-2" not in w.rotation_pro_labels(ctx)                         # Christmas one: December only
