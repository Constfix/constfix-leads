"""ENH2 (16 Dec): sales@ may send 40 cold emails today and 478+ firms wait - the 40 must go to the best leads. The email
queue was ordered by firms.score = the checker's score x the FORM-success prediction; now job potential x the checker's
own score (big managers still biggest first). Plus wrong-door mailboxes held, and a read-only send-order report.
No network."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from leadbot.audit import RODB
from leadbot.outreach_mail import address_rules as A
from leadbot.outreach_mail import send_order as S
from leadbot.outreach_mail.sender import candidates


def firm(ctx, name, domain, pot, check, score, bb=None, email=None, generic=1):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, check_score, "
                        "potential, big_blocks, is_corporate, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,datetime('now'))",
                        (name, domain, f"https://{domain}/", "tpo", "verified", "email", score, check, pot, bb))
    ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                  "mx_ok) VALUES (?,?,?,?,?,1,1)", (fid, email or f"info@{domain}", generic, f"https://{domain}/",
                                                    "own_site"))
    return fid


@pytest.fixture
def live(ctx):
    ctx.settings.dry_run = False
    return ctx


def test_new_firms_by_potential_times_checker_score_not_the_form_prediction(live):
    weak = firm(live, "Landmark Concepts", "landmark.co.uk", pot=0.56, check=1.3, score=1.28)
    strong = firm(live, "Craig Sheehan Ltd", "craigsheehan.co.uk", pot=0.72, check=0.95, score=0.31)  # form odds low
    unscored = firm(live, "Plain Lets", "plainlets.co.uk", pot=None, check=0.9, score=0.9)
    order = [fid for fid, _k in candidates(live, 10)]
    assert order == [strong, weak, unscored]                       # 0.684 > 0.56 > 0.45


@pytest.mark.email_live
def test_big_managers_stay_biggest_first(live):
    small_portal = firm(live, "Portal Lets", "portallets.co.uk", pot=0.9, check=0.9, score=0.9)
    live.db.execute("INSERT INTO firm_portals(firm_id, portal, url, how) VALUES (?,?,?,?)",
                    (small_portal, "fixflo", "https://portallets.fixflo.com/", "site"))
    big = firm(live, "Big Blocks Ltd", "bigblocks.co.uk", pot=0.4, check=0.5, score=0.5, bb=40)
    new = firm(live, "New Lets", "newlets.co.uk", pot=0.95, check=1.0, score=1.0)
    order = [fid for fid, _k in candidates(live, 10)]
    assert order.index(big) < order.index(small_portal) < order.index(new)


def test_wrong_door_mailboxes_are_held(live):
    fid = firm(live, "British Land", "britishland.com", 0.6, 1.0, 1.0, email="investor.relations@britishland.com",
               generic=0)
    for e in ("investor.relations@britishland.com", "security@openlett.com", "dubai@edemora.co.uk",
              "imfo@lettingguys.co.uk", "features@standard.co.uk"):
        c = {"email": e, "published_on_own_site": 1, "created_at": "2026-12-16 00:00:00", "firm_id": fid}
        dom = e.split("@")[1]
        assert A.static_hold(live, c, firm={"domain": dom, "checked_at": None}).startswith("not a mailbox"), e
    ok = {"email": "lettings@britishland.com", "published_on_own_site": 1, "created_at": "2026-12-16 00:00:00"}
    assert A.static_hold(live, ok, firm={"domain": "britishland.com", "checked_at": None}) is None


def test_send_order_report(live):
    a = firm(live, "Aston Pearl", "astonpearl.co.uk", 0.82, 0.8, 0.2, email="jane@astonpearl.co.uk", generic=0)
    b = firm(live, "Generic One", "genone.co.uk", 0.7, 0.9, 0.9)
    c = firm(live, "Generic Two", "gentwo.co.uk", 0.69, 0.9, 0.9)
    d = firm(live, "British Land", "britishland.com", 0.62, 1.0, 1.2, email="investor.relations@britishland.com",
             generic=0)
    e = firm(live, "Aston Pearl Lettings", "astonpearl.com", 0.3, 0.5, 0.5, email="bob@astonpearl.com", generic=0)
    ro = SimpleNamespace(db=RODB(live.db.path), limits=live.limits, settings=live.settings, now=live.now,
                         dry_run=False, paused=False)
    text = S.report(ro, n=3, left=5, mx=False)
    assert f"1. #{a} Aston Pearl (astonpearl.co.uk) - new; fit 0; rank 0.656" in text      # BLOCKB: fit shown
    assert f"2. #{b} Generic One" in text and f"3. #{e} Aston Pearl Lettings" in text   # share: int(3*0.34)=1 generic
    assert "generic inbox share used up today" in text and f"#{c} Generic Two" in text
    assert "no address passes (not a mailbox for a property enquiry" in text and f"#{d} British Land" in text
    assert "Near-duplicates among them: domain astonpearl" in text
    assert live.db.scalar("SELECT COUNT(*) FROM events WHERE type='email_held'") == 0   # read-only


def test_allowlist_has_the_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot outreach_mail.send_order --report --n 40 --left 20\n")[0].args == \
        ["outreach_mail.send_order", "--report", "--n", "40", "--left", "20"]
