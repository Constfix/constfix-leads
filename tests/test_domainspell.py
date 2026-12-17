"""DOMAINSPELL 17 Dec (HEARING-11 next step 2): emails are the hearing's weak spot (bench ~60%), and the misses are
mostly domains ('oakblock' -> 'allblock'). When the caller says the read-back is wrong, Sarah asks once 'Sorry, could
you spell that for me?' (the prompt's own second ask for an email) instead of 'say it again, slowly'; a domain spelled
on its own keeps the part before the 'at'. limits voice.email_spell_after_deny: robot (robot calls only, until Ray
decides real calls) | true | false. Fake data only: no network."""
import pytest
import yaml

from leadbot.voice import calls, consent, loopback, script, session as session_mod
from leadbot.voice.session import CallSession


def _row(ctx, number="+442079460999"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                         "imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', datetime('now'))",
                         (number,))


def _session(ctx, replies, token):
    cid = _row(ctx)
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"{token}{cid}"))
    replies = list(replies)

    def llm(system, user):
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    return CallSession(ctx, call_id, llm=llm)


@pytest.fixture
def spell(monkeypatch):
    """Set limits voice.email_spell_after_deny for the test (the live file keeps 'robot')."""
    real = session_mod._vlimit

    def setter(value):
        monkeypatch.setattr(session_mod, "_vlimit",
                            lambda ctx, key, default: value if key == "email_spell_after_deny" else real(ctx, key, default))
    return setter


def _to_read_back(ctx, robot=True, heard="contractors at all block dot co dot uk"):
    """Opening, 'Yeah, go on.', her pitch, 'best email?', then an address misheard -> her read-back."""
    s = _session(ctx, ["Right. So we're a repairs and maintenance contractor here in London. How does getting on your "
                       "list work?", "Lovely, what's the best email for that?"],
                 loopback.TOKEN_PREFIX if robot else "tok")
    s.opening()
    s.hear("Yeah, go on.")
    s.hear("Yes, send it over.")
    reply, end = s.hear(heard)
    assert reply == script.read_back("contractors@allblock.co.uk") and not end
    return s


def _kept(ctx, s):
    return ctx.db.one("SELECT email_given FROM voice_calls WHERE id=?", (s.call_id,))["email_given"]


# ---------------------------------------------------------------- 1. the spelled domain is read
@pytest.mark.parametrize("said", [
    "O, A, K, B, L, O, C, K dot co dot uk",
    "No, it's oakblock, O, A, K, B, L, O, C, K, dot co dot uk",
    "oak block dot co dot uk",
    "o-a-kblock.co.uk",                                  # Scribe's own way of writing a spelling
    "Sorry, the domain is oscar, alpha, kilo, block dot co dot uk",
    "after the at it's oak block, dot co, dot uk",
])
def test_a_domain_spelled_on_its_own_keeps_the_part_before_the_at(said):
    assert script.domain_in(said, "contractors@allblock.co.uk") == "contractors@oakblock.co.uk"


@pytest.mark.parametrize("said, previous", [
    ("contractors at oak block dot co dot uk", "contractors@allblock.co.uk"),   # a whole address: email_in's job
    ("O, A, K", "contractors@allblock.co.uk"),                                   # no dot: not a domain
    ("Sorry, hang on a sec.", "contractors@allblock.co.uk"),
    ("", "contractors@allblock.co.uk"),
    ("oak block dot co dot uk", None),                                           # nothing read back before
    ("oak block dot co dot uk", "not an address"),
])
def test_no_domain_no_guess(said, previous):
    assert script.domain_in(said, previous) is None


# ---------------------------------------------------------------- 2. the call: robot calls first
def test_a_robot_call_asks_to_spell_then_reads_the_fixed_address_back(ctx, spell):
    spell("robot")
    s = _to_read_back(ctx)
    reply, end = s.hear("No, that's not right.")
    assert reply == script.EMAIL_SPELL == "Sorry, could you spell that for me?" and not end
    reply, end = s.hear("O, A, K, B, L, O, C, K dot co dot uk")
    assert reply == script.read_back("contractors@oakblock.co.uk") and not end
    assert _kept(ctx, s) == "contractors@oakblock.co.uk"
    reply, end = s.hear("Yes, that's right.")
    assert reply.startswith(script.EMAIL_THANKS) and not end
    assert _kept(ctx, s) == "contractors@oakblock.co.uk"


def test_a_whole_address_spelled_again_is_taken_too(ctx, spell):
    spell("robot")
    s = _to_read_back(ctx)
    s.hear("No.")
    reply, _ = s.hear("contractors at O, A, K, B, L, O, C, K dot co dot uk")
    assert reply == script.read_back("contractors@oakblock.co.uk")


def test_real_calls_keep_the_old_ask_while_the_switch_is_robot(ctx, spell):
    spell("robot")
    s = _to_read_back(ctx, robot=False)
    reply, end = s.hear("No, that's not right.")
    assert reply == script.EMAIL_UNCLEAR and not end


def test_off_means_the_old_ask_on_every_call(ctx, spell):
    spell(False)
    s = _to_read_back(ctx)
    reply, _ = s.hear("No, that's not right.")
    assert reply == script.EMAIL_UNCLEAR


def test_the_spelling_ask_is_said_once_a_call(ctx, spell):
    spell(True)
    s = _to_read_back(ctx, robot=False)
    assert s.hear("No.")[0] == script.EMAIL_SPELL
    assert s.hear("O, A, K, B, L, O, K dot co dot uk")[0] == script.read_back("contractors@oakblok.co.uk")
    reply, end = s.hear("No, still wrong.")
    assert reply == script.EMAIL_UNCLEAR and not end                 # the second time: the old ask, never the same


# ---------------------------------------------------------------- 3. the words: nothing new for Ray to approve
def test_the_words_are_the_prompts_own_second_ask_and_the_approved_texts_are_untouched():
    assert f"'{script.EMAIL_SPELL}'" in script.SPOKEN_TIPS
    assert script.EMAIL_SPELL not in script.APPROVED_TEXTS
    assert script.texts_sha() == script.APPROVED_SHA and script.wording_approved()


def test_live_setting_is_on_for_real_calls_ray_23_16():
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["email_spell_after_deny"] is True
