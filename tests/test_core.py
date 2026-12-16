from leadbot.facts import check_text, SIGNATURE, OPT_OUT_LINE, SIGN_OFF

def good_body(text="I saw your firm manages 40 blocks in Hackney. We are a London repairs and maintenance contractor. Could we be added to your approved contractor list?"):
    return f"Hello,\n\n{text}\n\n{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{SIGNATURE}"

def test_signature_exact_and_clean_message_passes():
    r = check_text(good_body(), "Repairs contractor for Acme")
    assert r.ok, r.problems

def test_blocks_m25_and_arrival_time():  # launch test (d)
    assert not check_text(good_body("We cover everywhere inside the M25. Could we help?"), "x").ok
    assert not check_text(good_body("Our engineers arrive within 2 hours. Could we help?"), "x").ok
    assert not check_text(good_body("Call-out is £95 + VAT."), "x").ok
    assert not check_text(good_body(), "Re: your blocks").ok

def test_signature_mismatch_blocked():  # launch test (e)
    assert not check_text(good_body().replace("company no. 12550743", "company no. 1"), "x").ok

def test_seed_import(ctx):
    db = ctx.db
    assert db.is_suppressed("domain", "https://www.savills.co.uk/x")
    assert db.is_suppressed("domain", "thesafetyeffect.co.uk")
    assert db.scalar("SELECT COUNT(*) FROM contact_history WHERE channel='form' AND source!='forms_used:replied'") == 1330
    assert db.scalar("SELECT COUNT(*) FROM contact_history WHERE source='forms_used:replied'") == 19   # BLOCKB P2
    assert db.scalar("SELECT COUNT(*) FROM suppression WHERE kind='name'") > 100

def test_limits_locked(ctx):
    import pytest
    with pytest.raises(Exception):
        ctx.limits._data["email"] = {}
    with pytest.raises(AttributeError):
        ctx.limits.sha256 = "x"
    assert ctx.limits.get("email", "total_daily_cap") == 250

def test_budget(ctx, monkeypatch):
    from datetime import datetime, timezone
    from leadbot.budget import Budget
    monkeypatch.setattr(Budget, "_now", staticmethod(lambda: datetime.now(timezone.utc).replace(hour=13, minute=0)))
    b = ctx.budget
    assert b.cap_usd == 0                         # free mode
    assert b.can_spend("brave", 10)               # free allowance still usable
    b.set_cap(100)
    assert b.cost_of("places", 500) == 0
    b.record("places", 1000)
    assert abs(b.cost_of("places", 1000) - 35) < 1e-6
    assert b.set_cap(1000) == 300
