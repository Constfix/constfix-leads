"""Ray, 15 Dec 17:28: 'bot should never reply to our leads i have a ai for this soo remove from system'."""
from leadbot.outreach_mail import replies


def test_switch_is_off_by_default():
    assert replies.REPLIES_TO_LEADS is False


def test_send_draft_reply_refuses(ctx):
    assert replies.send_draft_reply(ctx, 1) is False


def test_warm_followup_draft_refuses(ctx):
    from leadbot.warm import make_followup_draft
    mid, text = make_followup_draft(ctx, 1)
    assert mid is None and "doesn't write replies" in text


def test_pending_apologies_are_marked_handled_not_sent(ctx, monkeypatch):
    sent = []
    monkeypatch.setattr(replies, "smtp_send", lambda *a, **k: sent.append(a))
    ctx.db.execute("INSERT INTO replies(mailbox, rfc_message_id, from_addr, subject, snippet, category, handled) "
                   "VALUES ('sales@constfix.co.uk','<x@y>','a@b.co.uk','Re: x','no thanks','stop',0)")
    replies._send_pending_apologies(ctx)
    assert sent == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM replies WHERE category='stop' AND handled=0") == 0
