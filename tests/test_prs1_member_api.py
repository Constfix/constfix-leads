"""PRS1 17 Dec: the Property Redress Scheme's member API (the call its own agent-finder page makes) names fields with
an 'fd' prefix (fdCompanyName, fdPostCode, fdId ...). Members are read from it (name / postcode / website / id only);
the person fields (title, first / last name), address lines, emails and phones never are. The register stays OFF
until a person switches it on (tunables finder.member_search.prs). Fake data only."""
from leadbot.finder import member_search as MS

ANSWER = [
    {"fdId": 101, "fdOrganisationType": 0, "fdCompanyName": "Oak Example Lettings Ltd", "fdTitle": "Mr.",
     "fdFirstName": "Pat", "fdLastName": "Example", "fdCorrespondanceAddressLine1": "1 High Street",
     "fdCorrespondanceAddressLine2": None, "fdPostCode": "SE1 7PB", "fdWebsite": "www.oakexamplelettings.co.uk",
     "fdEmail": "pat@oakexamplelettings.co.uk", "fdTelephone": "020 7946 0000", "fdRegisteredCoNo": "8994516"},
    {"fdId": 102, "fdCompanyName": "Elm Example Estates", "fdTitle": "Mrs", "fdFirstName": "Sam",
     "fdLastName": "Example", "fdPostCode": "WV1 3HT"},
    {"fdId": 103, "fdTitle": "Mr.", "fdFirstName": "Lee", "fdLastName": "Example", "fdPostCode": "N1 7GU"},
]


def test_prs_api_members_are_read_without_people_or_contacts():
    recs = MS.records_from_json(ANSWER, ("propertyredress.co.uk",))
    assert [r["name"] for r in recs] == ["Oak Example Lettings Ltd", "Elm Example Estates"]
    oak = recs[0]
    assert oak == {"mid": "101", "name": "Oak Example Lettings Ltd", "legal_name": None, "postcode": "SE1 7PB",
                   "url": "https://www.oakexamplelettings.co.uk/", "company_no": "08994516"}
    dump = repr(recs)
    for never in ("Pat", "Sam", "Lee", "Mr", "Mrs", "High Street", "@", "020 7946"):
        assert never not in dump, never


def test_title_still_names_a_firm_when_no_person_is_in_the_record():
    recs = MS.records_from_json([{"id": 7, "title": "Ash Example Block Management", "postcode": "E7 8NP"}])
    assert recs and recs[0]["name"] == "Ash Example Block Management"


def test_prs_is_on_in_the_repo_tunables(ctx):
    # SOURCES-ON 17 Dec: Ray 14:26 UK 'switch on' (tunables v23) - was OFF until he decided
    assert MS.enabled(ctx, "prs") is True and not MS.enabled(ctx, "cmp") and not MS.enabled(ctx, "moneyshield")
