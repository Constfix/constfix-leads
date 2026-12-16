"""LEAD3 16 Dec (Companies House yield): 98% of companies fail the name rule. Live sample (diag lead3-chnames-1/2):
SIC 68310 (estate / letting agencies) skipped 545 of 608 names because they don't say 'letting' / 'management' -
'X Estates', 'X Estate Agents', 'X Property Services', 'X & Co', 'X Partners', 'X Homes', 'X Real Estate' are what
estate agencies are called. The same name classes under 68320 (ch_bulk): website found for 7-16% (the average lookup
1.4%), 28-48% of the firms found pass the checker. Those classes are looked up now; plain names, bare 'X Properties'
and landlord / investment vehicles stay skipped; other codes unchanged."""
import pytest

from leadbot.finder import guess


@pytest.mark.parametrize("name", [
    "ALWYNE ESTATE AGENTS LIMITED", "AA ESTATE AGENCY LIMITED", "CLIFDEN ESTATES LIMITED", "BELMORE REAL ESTATE LTD",
    "ASTBERRYS PROPERTY SERVICES LIMITED", "WETHERELL & CO. (MAYFAIR) LTD.", "CLEWS & CO LIMITED",
    "GRACE MILLER AND CO LIMITED", "DRUCE & PARTNERS LIMITED", "ROBERT ALAN HOMES LIMITED",
    "SILK LONDON PROPERTY AGENTS LTD", "LG PROPERTY CONSULTANTS LTD"])
def test_estate_agency_names_under_68310_are_looked_up(name):
    assert guess.relevance(name, "68310")[0], guess.relevance(name, "68310")      # old: name doesn't say it


@pytest.mark.parametrize("name", [
    "AMBIWAY EDUCATION LTD", "AAO PROPERTIES LTD", "ADINSTONE LIMITED", "BELLPRIDE INVESTMENTS LIMITED",
    "CROFTLEY DEVELOPMENTS LIMITED", "JAYCO LIMITED", "ACME COACHES LTD", "CHRISMIKE INVESTMENTS LTD",
    "SMITH ESTATES HOLDINGS LIMITED"])
def test_plain_names_properties_and_vehicles_stay_skipped(name):
    assert guess.relevance(name, "68310")[0] == 0


def test_other_codes_unchanged():
    assert guess.relevance("CLIFDEN ESTATES LIMITED", "68209")[0] == 0
    assert guess.relevance("ROBERT ALAN HOMES LIMITED", "55900")[0] == 0
