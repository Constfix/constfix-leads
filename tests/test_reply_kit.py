"""IMP2c (16 Dec): the reply kit. A person's interested / certificates reply -> Ray's Telegram gets the ConstFix
documents + a one-line suggested answer to forward himself. Nothing ever goes to the lead; SafeContractor is held back
(wrong company number on the certificate) and flagged."""
from leadbot.outreach_mail import reply_kit as K
from tests.test_mail import SALES, FakeIMAP, FakeSMTP, inbound, m, sent  # noqa: F401  fixtures


def _files(ctx):
    return [kw["file"] for t, kw in ctx.notifier.sent if t.startswith("[file] ")]


def _kit_texts(ctx):
    return [t for t, _ in ctx.notifier.sent if t.startswith("📎 Reply kit")]


def test_certificates_reply_gets_the_kit_and_nothing_goes_to_the_lead(m, sent):
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    smtp_before = len(FakeSMTP.sent)
    FakeIMAP.add(SALES, inbound("Sarah Jones <sarah@acmeblocks.co.uk>", f"Re: {subj}",
                                "Thanks Ray, please send your insurance certificate and we can add you.", mid))
    poll_replies(m)
    assert len(FakeSMTP.sent) == smtp_before                                   # never sent to the lead
    (kit,) = _kit_texts(m)
    assert "Acme Blocks Ltd" in kit and "hasn't sent anything to them" in kit
    assert K.SUGGEST_DOCS in kit and "SSIP Portal" in kit
    assert "07618138" in kit and K.CORRECT_COMPANY_NO in kit and "NOT attached" in kit
    files = _files(m)
    assert [f.rsplit("/", 1)[1] for f in files] == ["capability_statement.pdf", "insurance_certificate_2026-27.pdf",
                                                    "chas_certificate.pdf"]
    assert not any("safecontractor" in f for f in files)
    ev = m.db.scalar("SELECT data FROM events WHERE type='reply_kit' AND firm_id=?", (fid,))
    assert ev and '"sent": 3' in ev and '"safecontractor_held": true' in ev


def test_kit_only_once_per_firm_within_30_days(m, sent):
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "Yes, we're interested, please send details.", mid))
    poll_replies(m)
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "Also please send your CHAS certificate.", mid))
    poll_replies(m)
    assert len(_kit_texts(m)) == 1 and len(_files(m)) == 3


def test_reply_not_worth_a_kit_gets_none(m, sent):
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "We'll keep your details on file, thanks.", mid))
    poll_replies(m)
    assert not _kit_texts(m) and not _files(m)


def test_switch_off(m, sent, monkeypatch):
    monkeypatch.setattr(K, "on", lambda ctx: False)
    from leadbot.outreach_mail import poll_replies
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("sarah@acmeblocks.co.uk", f"Re: {subj}", "Please send your insurance certificate.", mid))
    poll_replies(m)
    assert not _kit_texts(m) and not _files(m)


def test_suggestions_are_memory_facts_only():
    assert K.wanted("interested") and K.wanted("other", "can you send your RAMS and insurance?")
    assert not K.wanted("keep_on_file", "we'll keep you on file")
    for s in (K.SUGGEST_DOCS, K.SUGGEST_INTERESTED):
        assert "£" not in s.replace("£5m", "").replace("£10m", "") and "120" not in s
        assert "Urang" not in s and "already working for" not in s and "http" not in s
    assert K.suggestion("certs") == K.SUGGEST_DOCS and K.suggestion("interested") == K.SUGGEST_INTERESTED
    assert K.suggestion("interested", "please send your insurance") == K.SUGGEST_DOCS


def test_live_config_switch_is_on(ctx):
    assert K.on(ctx) is True
    docs, held = K.documents()
    assert [d["key"] for d in docs] == ["capability", "insurance", "chas"] and held is True
