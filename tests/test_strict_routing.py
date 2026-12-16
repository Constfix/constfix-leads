"""Lead 16 Dec (release 6): LEAD3's relink ladder ('exact name', 'name + area'), the agents job's old name links and
directory name matches may stay as HINTS, but only a STRICT link (company number, exact name + the agent's office /
registered postcode: ch_agents.link_how) moves a firm to the big-manager email lane, picks the 'blocks' wording or
raises its priority (agents.boost_verified, potential, the email queue order). Before this, a name match alone - even
with no link at all (big_managers.ch_blocks by_name) - did all of that."""
import pytest

from leadbot.checker import big_managers as bm
from leadbot.finder import agents
from tests.test_big_managers import _agents, _contact, _firm

pytestmark = [pytest.mark.email_live]
OWN = [{"email": "info@quillbrookblocks.test"}]
WEAK = ("name_only", "relink: exact name", "relink: name + area", "directory: name", "unproved", None)


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_routing_at_check_needs_a_strict_link(ctx):
    fid = _firm(ctx)
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state) VALUES ('quillbrook block management', "
                   "'QUILLBROOK BLOCK MANAGEMENT LTD', 121, 'done')")          # same name, not linked: old by_name
    assert bm.route(ctx, row(ctx, fid), "", "form", OWN, "quillbrookblocks.test")[:2] == ("form", 0)
    for weak in WEAK:
        _agents(ctx, fid, 121, how=weak)
        assert bm.route(ctx, row(ctx, fid), "", "form", OWN, "quillbrookblocks.test")[0] == "form", weak
        assert bm.ch_blocks(ctx.db, row(ctx, fid)) == 0
    _agents(ctx, fid, 121)                                                       # strict: company number (check)
    ch, n, why = bm.route(ctx, row(ctx, fid), "", "form", OWN, "quillbrookblocks.test")
    assert (ch, n) == ("email", 121) and "Companies House" in why


def test_sweep_and_is_big_need_a_strict_link(ctx, monkeypatch):
    monkeypatch.setattr("leadbot.checker.contact_sendable", lambda c, x: True)
    weak, strict = _firm(ctx), _firm(ctx, "Axeford Block Management Ltd", "axefordblocks.test")
    _agents(ctx, weak, 121, how="relink: exact name")
    _agents(ctx, strict, 78, "Axeford Block Management Ltd", how="name + office postcode (refresh)")
    _contact(ctx, weak, "info@quillbrookblocks.test")
    _contact(ctx, strict, "info@axefordblocks.test")
    assert bm.sweep(ctx) == {"looked": 1, "moved": 1, "no_address": 0}
    ch = {r["id"]: r["channel"] for r in ctx.db.all("SELECT id, channel FROM firms")}
    assert ch[weak] == "form" and ch[strict] == "email"
    ctx.db.execute("UPDATE firms SET channel='email', big_blocks=NULL")
    assert not bm.is_big(ctx, row(ctx, weak)) and bm.is_big(ctx, row(ctx, strict))


def test_blocks_wording_needs_a_strict_link(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, status, source, firm_type) VALUES ('Harlow Lets Ltd', "
                        "'harlowlets.test', 'verified', 'test', 'letting agent')")
    _agents(ctx, fid, 5, "Harlow Lets Ltd", how="name_only")
    assert not bm.manages_blocks(ctx, row(ctx, fid))                    # 'the properties you manage'
    _agents(ctx, fid, 5, "Harlow Lets Ltd")
    assert bm.manages_blocks(ctx, row(ctx, fid))


def test_score_boost_only_for_a_strict_link_and_taken_back(ctx):
    fid = _firm(ctx)
    ctx.db.execute("UPDATE firms SET score=1.0, checked_at='2026-12-16 10:00:00' WHERE id=?", (fid,))
    _agents(ctx, fid, 99, how="relink: name + area")
    agents.boost_verified(ctx)
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) == 1.0          # a hint: no boost
    _agents(ctx, fid, 99)
    agents.boost_verified(ctx)
    boosted = ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,))
    assert boosted == pytest.approx(agents.boost({"blocks": 99, "new_blocks": 0, "gained": 0}), abs=0.002)
    ctx.db.execute("UPDATE ch_agents SET link_how='name_only'")                         # no longer proved
    agents.boost_verified(ctx)
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) == pytest.approx(1.0, abs=0.002)


def test_potential_and_email_queue_order_count_strict_links_only(ctx):
    from leadbot.checker import potential as P
    from leadbot.outreach_mail import sender
    from leadbot.outreach_mail.common import day_bounds, sentlike, today

    def big_lane():                                                       # Ray's big-manager email group, first
        return [r["id"] for r in sender._big_managers_due(ctx, sentlike(ctx), day_bounds(today(ctx))[0], 10)]
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate, "
                        "firm_type, segment, company_type, company_status) VALUES ('CRAIG SHEEHAN LIMITED', "
                        "'craigsheehan.co.uk', 'https://craigsheehan.co.uk/', 'test', 'verified', 'email', 1.0, 1, "
                        "'property management firm', 'core', 'ltd', 'active')")
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                  "mx_ok, verify_status) VALUES (?, 'info@craigsheehan.co.uk', 1, 'https://craigsheehan.co.uk/', "
                  "'own_site', 1, 1, 'good')", (fid,))
    bm.ensure_columns(ctx.db)
    _agents(ctx, fid, 32, "CRAIG SHEEHAN", how="name_only")
    assert P._ch_blocks(ctx.db, fid) == 0
    assert fid not in big_lane()                                          # not in Ray's big-manager email group
    _agents(ctx, fid, 32, "CRAIG SHEEHAN")
    assert P._ch_blocks(ctx.db, fid) == 32 and big_lane() == [fid]


def test_directory_member_name_match_is_a_hint_unless_proved(ctx):
    from leadbot.finder import ch_bulk, directories
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state) VALUES ('ravensmoor block management', "
                   "'RAVENSMOOR BLOCK MANAGEMENT LTD', 78, 'new')")
    a = directories.agent_match(ctx, "Ravensmoor Block Management Limited")
    assert directories.agent_strict(ctx, a, "Ravensmoor Block Management Limited", "SW1V 1PX") is None
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, care_of, state) VALUES "
                   "('RV1', '1 RAVEN COURT RTM LTD', '1 raven court rtm', '98000', 'core', 'SW1V 1PX', "
                   "'RAVENSMOOR BLOCK MANAGEMENT LTD', 'done')")
    assert directories.agent_strict(ctx, a, "Ravensmoor Block Management Limited", "SW1V 1PX") == "name + office postcode"
    assert directories.agent_strict(ctx, a, "Ravensmoor Block Management Limited", "E1 1AA") is None


def test_old_links_are_judged_before_the_first_boost(ctx):
    """Right after the release old links have no link_how yet: boost_verified judges them first (once), so a proved
    old link keeps its boost and a name-only one doesn't get one."""
    from leadbot.finder import ch_bulk
    fid = _firm(ctx)
    ctx.db.execute("UPDATE firms SET score=1.0, checked_at='2026-12-16 10:00:00', company_no='08123456' WHERE id=?",
                   (fid,))
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, state) VALUES ('08123456', "
                   "'QUILLBROOK BLOCK MANAGEMENT LTD', 'quillbrook block management', '68320', 'core', 'done')")
    _agents(ctx, fid, 40, how=None)                                        # an old link: not judged yet
    assert agents.boost_verified(ctx) == 1
    assert ctx.db.scalar("SELECT link_how FROM ch_agents") == "company number (re-proved)"
    assert ctx.db.scalar("SELECT score FROM firms WHERE id=?", (fid,)) > 1.0


def test_record_segment_name_match_is_a_hint_without_the_block_boost(ctx):
    """checker/records: a thin site whose name matches a Companies House agent still gets the 'core' segment hint,
    but only a proved agent gets the 'managing agent' firm type that earns the x1.4 block-manager boost."""
    from leadbot.checker import records
    from leadbot.checker.rules import BLOCK_MANAGER
    fid = _firm(ctx, "Kestrel Residential Ltd", "kestrel.test")
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks) VALUES ('kestrel residential', 'KESTREL RESIDENTIAL', 4)")
    seg, ftype, why = records.record_segment(ctx, row(ctx, fid))
    assert seg == "core" and "4 block companies" in why and not BLOCK_MANAGER.search(ftype)   # name only: no boost
    ctx.db.execute("UPDATE ch_agents SET firm_id=?, link_how='name_only'", (fid,))
    assert not BLOCK_MANAGER.search(records.record_segment(ctx, row(ctx, fid))[1])
    ctx.db.execute("UPDATE ch_agents SET link_how='company number (check)'")
    seg, ftype, why = records.record_segment(ctx, row(ctx, fid))
    assert BLOCK_MANAGER.search(ftype) and why == "4 block companies registered care of it at Companies House"
