"""EMAILNATO 17 Dec (seen while building DOMAINSPELL): a whole address with commas between the phonetic-alphabet
words or between the domain's words ('contractors at oscar, alpha, kilo, block dot co dot uk') came back None:
the letters were joined but the comma before the next word stayed inside the domain. Commas never sit in a domain
name, so the part after the 'at' (up to its first dot) loses them. Fake data only."""
import pytest

from leadbot.voice import script


@pytest.mark.parametrize("said, want", [
    ("contractors at oscar, alpha, kilo, block dot co dot uk", "contractors@oakblock.co.uk"),
    ("contractors at oak, block dot co dot uk", "contractors@oakblock.co.uk"),
    ("Maintenance at Hallmark, Lettings dot co dot uk.", "maintenance@hallmarklettings.co.uk"),
    ("admin at oscar, alpha, kilo, block, co uk", "admin@oakblock.co.uk"),               # 'co uk' said without 'dot'
    ("info at riverside, homes com", "info@riversidehomes.com"),
])
def test_commas_inside_the_domain_name_are_dropped(said, want):
    assert script.email_in(said) == want


@pytest.mark.parametrize("said, want", [                 # what already worked still works
    ("contractors at oak block dot co dot uk", "contractors@oakblock.co.uk"),
    ("contractors at oak block dot co dot uk, thanks.", "contractors@oakblock.co.uk"),
    ("B, L, O, C, K, S at hallmark dot co dot uk", "blocks@hallmark.co.uk"),
    ("admin, A, D, M, I, N, at oakblock dot co dot uk", "admin@oakblock.co.uk"),
    ("contractors@oakblock.co.uk", "contractors@oakblock.co.uk"),
    ("info at oakblock dot co dot uk. And the phone's fine too.", "info@oakblock.co.uk"),
])
def test_addresses_that_worked_still_do(said, want):
    assert script.email_in(said) == want


def test_no_address_still_none():
    assert script.email_in("We're at the office, ring back later.") is None
