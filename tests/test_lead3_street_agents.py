"""LEAD3 16 Dec: '<street word> ... property management / surveying' names under 68320.

guess.BUILDING reads a street / building word in front of 'management' as a residents' management company. Live
(diag lead3-chnames-1, 871 names of three 68320 slices) that also threw away managing agents named after a street:
'CARLTON GROVE SURVEYING AND PROPERTY MANAGEMENT LTD', 'NORTH ROAD PROPERTY MANAGEMENT LTD'. Residents' companies call
themselves 'X Court Management (Company)', '(Management)', 'Freehold', 'Residents', 'RTM' - not 'property management',
'surveyors' or 'lettings'. Now, under 68320 and for a block company's care-of agent (guess.MGMT_CODES), a name whose
words after its last street word say what an agent does is looked up; every residents' form stays skipped.
Names below are real Companies House names from the live slices unless marked otherwise."""
import pytest

from leadbot.finder import guess

SKIP = "landlord vehicle or residents' company"


@pytest.mark.parametrize("name", [
    "CARLTON GROVE SURVEYING AND PROPERTY MANAGEMENT LTD",       # live 68320, skipped before
    "NORTH ROAD PROPERTY MANAGEMENT LTD",                        # live 68320, skipped before
])
def test_street_named_agents_under_68320_are_looked_up(name):
    assert guess.relevance(name, "68320") == (3, "ok")             # old: (0, residents' company)
    assert guess.relevance(name, "98000")[0] == 3                  # the same name as a block company's care-of agent


@pytest.mark.parametrize("name", [
    # live 68320 names skipped as residents' companies - all stay skipped
    "ASTON SQUARE MANAGEMENT LTD", "BURWOOD PLACE MANAGEMENT LIMITED", "CABLE STREET MANAGEMENT LIMITED",
    "CLAPHAM MANOR MANAGEMENT LIMITED", "FREYA COURT MANAGEMENT LTD", "HILL GATE WALK MANAGEMENT LIMITED",
    "SPEECHLY MEWS MANAGEMENT LIMITED", "MARSH ROAD PINNER MANAGEMENT LIMITED", "BRECON CLOSE FREEHOLD LIMITED",
    "SOMERSET COURT RESIDENTS COMPANY LIMITED", "LADYMERE PLACE RESIDENTS MANAGEMENT COMPANY LIMITED",
    "GROSVENOR COURT (GROVE ROAD) MANAGEMENT COMPANY LIMITED", "MAPLE LODGE MANAGEMENT COMPANY LIMITED",
    "DUNRAVEN STREET (LONDON) MANAGEMENT LIMITED", "54 CALLCOTT ROAD ESTATE MANAGEMENT LIMITED",
    "HONYWOOD ROAD BUSINESS PARK MANAGEMENT COMPANY LIMITED",
    # made-up residents' forms that borrow an agent phrase: numbered, bracketed, 'management company', RTM
    "17 PARK ROAD PROPERTY MANAGEMENT LTD", "ELM COURT (PROPERTY MANAGEMENT) LIMITED",
    "ELM COURT PROPERTY MANAGEMENT COMPANY LIMITED", "ELM COURT RTM PROPERTY MANAGEMENT LTD",
])
def test_residents_companies_stay_skipped(name):
    assert guess.relevance(name, "68320") == (0, SKIP)


def test_agent_phrase_must_come_after_the_street_word():
    # 'estate management' / 'building management' after a street word are residents' wording too: still skipped
    assert guess.relevance("PARK VIEW ESTATE MANAGEMENT LTD", "68320") == (0, SKIP)
    assert guess.relevance("VICTORIA HOUSE BUILDING MANAGEMENT LTD", "68320") == (0, SKIP)
    assert guess.street_agent("NORTH ROAD PROPERTY MANAGEMENT LTD")
    assert not guess.street_agent("CABLE STREET MANAGEMENT LIMITED")
    assert not guess.street_agent("ELM COURT (PROPERTY MANAGEMENT) LIMITED")


@pytest.mark.parametrize("code", ["68201", "68209"])
def test_other_codes_unchanged(code):
    # landlords' codes keep the old street rule
    assert guess.relevance("NORTH ROAD PROPERTY MANAGEMENT LTD", code)[0] == 0
