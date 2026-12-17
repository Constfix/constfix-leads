"""COMPANY-FACTS 17 Dec - Ray (16:34 UK) 'give Sarah all the company knowledge'; FACTS-FINDER from his inbox,
website, certificates and forms; Ray's answers 16:45 UK (DBS, response, emergency number, vans, invoices, Liverpool,
SafeContractor); the lead from Tradify 16:50 UK; Ray (owner) ~16:55 UK: 'over thirty thousand jobs'.
script.COMPANY_FACTS goes in the prompt after Ray's own prompt and RAY_FACTS (both verbatim), behind limits
voice.company_facts (default on) and voice.company_facts_items; check_reply lets the facts through and still blocks
what is never said on a call. Fake data only."""
import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession


class L:
    """Limits with a voice override."""
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if len(keys) == 2 and keys[0] == "voice" and keys[1] in self.voice:
            return self.voice[keys[1]]
        return self.base.get(*keys, default=default)


def _session(ctx, replies, seen=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460993', 'Oak Block Management Ltd', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tokF', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append(system)
        return replies.pop(0)
    return CallSession(ctx, call_id, llm=llm)


# ---------------------------------------------------------------- 1. the prompt: after Ray's text, behind the switch
def test_the_facts_are_on_by_default_after_rays_own_prompt_and_facts(ctx):
    assert script.facts_on(ctx.limits)
    block = script.company_facts(ctx.limits)
    sp = script.system_prompt("Oak Ltd", None, True, facts=block)
    assert script.RAY_PROMPT in sp and script.RAY_FACTS in sp                  # Ray's words, unchanged
    assert sp.index(script.RAY_FACTS) < sp.index("# More about ConstFix") < sp.index("Most replies are under 20 words")
    for line in ("All our operatives are DBS checked.", "We've got eight vans.", "For emergencies they can ring us on "
                 "020 3290 8568.", "We invoice after the job", "CHAS and SafeContractor accredited",
                 "We've done over thirty thousand jobs since we started.", "RTM and residents' management companies",
                 "once a job's quoted and approved we get it done as soon as possible"):
        assert line in sp, line
    assert "and 'More about ConstFix'" in sp
    assert "8144" not in sp and "Liverpool" not in sp and "three thousand" not in sp


def test_the_session_puts_them_in_its_prompt(ctx):
    seen = []
    s = _session(ctx, ["Brilliant. Who looks after contractors there?"], seen)
    s.opening()
    s.hear("Yeah, go on.")
    assert "# More about ConstFix" in seen[-1] and script.RAY_FACTS in seen[-1]


def test_off_means_ray_facts_only(ctx):
    off = L(ctx.limits, company_facts=False)
    assert script.company_facts(off) == "" and not script.facts_on(off)
    sp = script.system_prompt("Oak Ltd", None, True, facts=script.company_facts(off))
    assert "More about ConstFix" not in sp and script.RAY_FACTS in sp


def test_items_switch_one_by_one_and_extra_lines(ctx):
    some = L(ctx.limits, company_facts_items=["dbs", "team", "nonsense"], company_facts_extra=["We do Saturdays too."])
    block = script.company_facts(some)
    assert "DBS checked" in block and "eight vans" in block and "Zurich" not in block
    assert block.index("DBS") < block.index("eight vans") and "- We do Saturdays too.\n" in block


def test_the_limits_file_lists_every_fact(ctx):
    from pathlib import Path

    import yaml
    v = yaml.safe_load(Path("config/limits.yaml").read_text())["voice"]
    assert v["company_facts"] is True and set(v["company_facts_items"]) == set(script.COMPANY_FACTS)


# ---------------------------------------------------------------- 2. check_reply: the facts pass, the never-says don't
@pytest.mark.parametrize("ok", [
    "We're insured with Zurich, with five million public liability, ten million employers' liability and a hundred "
    "thousand pounds professional indemnity.",
    "Electrical work goes through our NICEIC-registered electrical subcontractor.",
    "We already work through Fixflo.", "All our operatives are DBS checked.", "We're CHAS and SafeContractor accredited.",
    "For emergencies you can ring us on 020 3290 8568.", "We've got eight vans.",
    "We invoice after the job, paid by bank transfer.", "We've done over thirty thousand jobs since we started.",
    "We move fast on emergencies, and once a job's quoted and approved we get it done as soon as possible.",
    "Most of our work is for London managing agents, RTM and residents' management companies and housing providers.",
    "We supply, fit and repair FD30 and FD60 fire doors.", "We're open 24/7, including Christmas Day and Boxing Day.",
])
def test_the_facts_pass(ok):
    assert script.check_reply(ok, facts=True)[1] is None, ok


@pytest.mark.parametrize("bad, why", [
    ("We've got an office in Liverpool.", "never said on a call"),
    ("Our warranty is insurance-backed.", "never said on a call"),
    ("We've done 12,450 jobs so far.", "never said on a call"),
    ("We've done over thirteen thousand jobs.", "never said on a call"),
    ("We take card payments.", "never said on a call"),
    ("We're on 30-day payment terms.", "never said on a call"),
    ("We're NICEIC registered.", "accreditation"),
    ("We're Constructionline and TrustMark approved.", "accreditation"),
    ("Ring 020 8144 8113 for emergencies.", "other number"),
    ("We can be there within two hours.", "time or date"),
    ("Our fire doors are third-party certified.", "fire-door certification"),
    ("It's about eighty quid an hour.", "price"),
    ("We work for Foxtons a lot.", "client named"),
    ("We cover the Home Counties.", "area wording"),
])
def test_never_said_on_a_call(bad, why):
    assert script.check_reply(bad, facts=True) == (script.FALLBACK, why), bad


def test_the_indemnity_amount_needs_the_facts():
    line = "And a hundred thousand pounds professional indemnity."
    assert script.check_reply(line, facts=False)[1] == "price" and script.check_reply(line, facts=True)[1] is None


# ---------------------------------------------------------------- 3. details only when asked
def test_insurance_amounts_only_when_asked(ctx):
    s = _session(ctx, ["We're insured with Zurich, five million public liability. Who looks after contractors there?",
                       "We're insured with Zurich, five million public liability and ten million employers' "
                       "liability."])
    s.opening()
    assert s.hear("Yeah, go on.")[0] == "Who looks after contractors there?"     # not asked: no amounts
    assert "five million" in s.hear("What insurance have you got?")[0]


@pytest.mark.parametrize("words, said, why", [
    ("Our company number is 12550743.", "Okay.", "company number not asked for"),
    ("Our company number is 12550743.", "What's your company number?", None),
    ("We're rated 4.8 from 43 reviews on Trustpilot.", "Okay.", "review numbers not asked for"),
    ("We're rated 4.8 from 43 reviews on Trustpilot.", "What are your reviews like?", None),
])
def test_unasked_detail(words, said, why):
    assert script.unasked_detail(words, said) == why


def test_where_are_you_based_is_not_the_address():
    assert not script.asks_address("Where are you based?") and script.asks_address("What's your registered address?")


def test_approved_texts_unchanged():
    assert script.wording_approved()
