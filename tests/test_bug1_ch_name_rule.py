"""BUG1 16 Dec (coordinator: is the Companies House name rule throwing real managers away?). Live test: of 500 verified
/ contacted core firms found by other sources, the rule skipped 36 - 16 'X Properties', 3 'X Asset Management', 2 plain
names. Under 68320 and for an RMC's care-of agent they are now looked up; elsewhere they stay skipped. The bulk register
snapshot is read once more so the companies skipped before get their turn."""
from leadbot.finder import ch_bulk, guess
from leadbot.finder import companies_house as ch

LIVE_REAL = ["FAIRDEAL PROPERTIES LTD", "ISLINGTON PROPERTIES LTD", "KNIGHT YOUNG PROPERTIES LTD",
             "YES PROPERTIES LTD", "BALLYMORE ASSET MANAGEMENT LTD", "AMANAH ASSET MANAGEMENT LTD",
             "DEMACHIN PROPERTY ASSET MANAGEMENT LTD", "ESTATE MANAGEMENT LONDON LTD", "LONDON ESTATES LTD"]


def test_real_managers_are_kept_under_68320_and_as_care_of_agents():
    for n in LIVE_REAL:
        assert guess.relevance(n, "68320")[0] > 0, n
        assert guess.relevance(n, ch.RMC)[0] > 0, n


def test_elsewhere_they_stay_landlord_vehicles():
    for code in (None, "68209", "68201"):
        assert guess.relevance("SMITH PROPERTIES LTD", code)[0] == 0, code
        assert guess.relevance("OAK ASSET MANAGEMENT LTD", code)[0] == 0, code
    for n in ("ABC HOLDINGS LTD", "12 ELM ROAD MANAGEMENT LIMITED", "ELM COURT (MANAGEMENT) LIMITED",
              "PARKVIEW RTM COMPANY LIMITED", "KHAN INVESTMENTS LTD", "LONDON LTD", "OAK CAPITAL VENTURES LTD",
              "ACME CLEANING LTD"):
        assert guess.relevance(n, "68320")[0] == 0, n


def test_plain_agent_names_still_need_proof_on_the_site():
    assert guess.needs_proof("LONDON ESTATES LTD") and guess.needs_proof("ESTATE MANAGEMENT LONDON LTD")


def test_bulk_register_keeps_them_and_a_care_of_properties_agent():
    row = {"CompanyStatus": "Active", "RegAddress.PostCode": "N1 1AA", "SICCode.SicText_1": "68320 - Management",
           "CompanyName": "FAIRDEAL PROPERTIES LTD", "CompanyNumber": "01234567", "IncorporationDate": "01/01/2010"}
    codes = ch_bulk.wanted_codes()
    assert ch_bulk.keep(row, codes)["name"] == "FAIRDEAL PROPERTIES LTD"
    assert ch_bulk.keep({**row, "SICCode.SicText_1": "68209 - Letting"}, codes) is None


def test_the_snapshot_is_read_once_more_for_the_new_rule(ctx):
    ch_bulk.ensure_table(ctx)                                   # fresh table: the first load uses the new rule
    assert ctx.db.kv_get(ch_bulk.NAME_RULES_KEY) == ch_bulk.NAME_RULES_VERSION
    ctx.db.kv_set(ch_bulk.NAME_RULES_KEY, "1")                  # the live bot: loaded under the old rule
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-15")
    ctx.db.kv_set(ch_bulk.LOAD_KEY, '{"part": 3}')              # a load part-way: wait for it to end
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-15" and ctx.db.kv_get(ch_bulk.NAME_RULES_KEY) == "1"
    ctx.db.kv_set(ch_bulk.LOAD_KEY, "")
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "" and ctx.db.kv_get("ch_bulk_checked") == ""
    assert ctx.db.one("SELECT 1 FROM events WHERE type='ch_bulk_reload' AND data LIKE '%name rules v2%'")
    ctx.db.kv_set("ch_bulk_snapshot", "2026-12-15")             # read again: once only
    ch_bulk.ensure_table(ctx)
    assert ctx.db.kv_get("ch_bulk_snapshot") == "2026-12-15"
