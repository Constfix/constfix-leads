"""IMP2b (16 Dec): the dashboard 'which wording gets replies' card leads with Ray's live sets, folds every older
per-angle wording into one group, and keeps auto-replies apart from person replies."""
import sqlite3

from leadbot.outreach_mail import writer as w
from leadbot.webapp import data
from leadbot.webapp.data import UK
from datetime import datetime


def _seed(db):
    def firm(dom):
        return db.insert("INSERT INTO firms(name, domain, website, source, status, segment, is_corporate) "
                         "VALUES (?,?,?,?,?,?,1)", (dom, dom, f"https://{dom}/", "test", "contacted", "core"))

    def msg(fid, variant, t, channel="form", body_variant=None):
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, variant, "
                  "body_variant) VALUES (?,?,?,?,?,?,?,?,?)",
                  (fid, channel, "first", "x", "sent", t, t, variant, body_variant))

    def reply(fid, cat, t):
        db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
                  (fid, "sales@constfix.co.uk", "x@y", cat, t))

    a, b, c, d, e = (firm(f"f{i}.co.uk") for i in range(5))
    msg(a, "form-pro-1", "2026-12-16 09:00:00")
    reply(a, "autoack", "2026-12-16 09:01:00")
    reply(a, "autoack", "2026-12-16 09:02:00")          # a second ack for the same form counts once
    msg(b, "form-pro-2", "2026-12-16 09:10:00")
    reply(b, "interested", "2026-12-16 11:00:00")
    msg(c, "form-approved-3", "2026-12-15 15:00:00")     # older wording
    reply(c, "autoack", "2026-12-15 15:01:00")
    msg(d, "form-approved-1-nf", "2026-12-15 16:00:00")  # older no-fact wording
    msg(e, None, "2026-12-15 17:00:00", channel="email", body_variant="email-approved_contractor-1")
    reply(e, "autoack", "2026-12-15 17:05:00")
    reply(e, "certs", "2026-12-15 18:00:00")
    return a, b


def test_acks_are_counted_apart_and_once_per_message(ctx):
    _seed(ctx.db)
    q = ctx.db.all
    acks = w.variant_acks(lambda s, p: q(s, p))
    assert acks == {"form-pro-1": 1, "form-approved-3": 1}
    st = w.variant_stats(lambda s, p: q(s, p))
    assert st["form-pro-1"]["replied"] == 0 and st["form-pro-2"]["replied"] == 1 and st["form-pro-2"]["positive"] == 1
    assert w.variant_acks(lambda s, p: q(s, p), channel="email") == {"email-approved_contractor-1": 1}


def test_card_leads_with_rays_live_set_and_folds_older_wording(ctx):
    _seed(ctx.db)
    con = sqlite3.connect(ctx.db.path)
    con.row_factory = sqlite3.Row
    limits = {"forms": {"message_set": "pro", "rotation_set": "old"}}
    out = data.messages(con, limits, datetime(2026, 12, 16, 12, 0, tzinfo=UK), False)
    titles = [g["group"] for g in out["groups"]]
    assert titles[0] == "Forms · your messages (live since 16 Dec)"
    assert "Forms · 2-week repeats in your style" not in titles            # switched off and never sent
    live = out["groups"][0]
    assert [v["variant"] for v in live["variants"]] == list(w.FORM_PRO_VARIANTS)
    pro1 = next(v for v in live["variants"] if v["variant"] == "form-pro-1")
    pro2 = next(v for v in live["variants"] if v["variant"] == "form-pro-2")
    assert (pro1["sent"], pro1["acks"], pro1["replied"]) == (1, 1, 0)
    assert (pro2["sent"], pro2["acks"], pro2["replied"], pro2["positive"]) == (1, 0, 1, 1)
    older = next(g for g in out["groups"] if g.get("folded"))
    assert older["group"] == "Forms · older wording (before 16 Dec)"
    assert {v["variant"] for v in older["variants"]} == {"form-approved-3", "form-approved-1-nf"}
    assert titles.index("Forms · older wording (before 16 Dec)") < titles.index(
        "Emails · Approved contractor (block managers, agents)")             # emails come after the forms
    em = next(g for g in out["groups"] if g["channel"] == "email")["variants"][0]
    assert (em["acks"], em["replied"]) == (1, 1)


def test_repeats_in_rays_style_show_once_switched_on(ctx):
    _seed(ctx.db)
    con = sqlite3.connect(ctx.db.path)
    con.row_factory = sqlite3.Row
    out = data.messages(con, {"forms": {"message_set": "pro", "rotation_set": "pro"}},
                        datetime(2026, 12, 16, 12, 0, tzinfo=UK), False)
    rot = next(g for g in out["groups"] if g["group"] == "Forms · 2-week repeats in your style")
    assert rot["live"] is True and [v["variant"] for v in rot["variants"]] == list(w.ROTATION_PRO_VARIANTS)
