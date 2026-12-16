"""BUG1 (coordinator 16 Dec): the one-time re-judge of verified, never-contacted firms with the CURRENT fit rules
(checker/rejudge.py). Clear rejects only, logged, reversible, switchable, never a firm anyone engaged with."""
import json
from types import SimpleNamespace

import pytest

from leadbot.checker import rejudge as RJ
from tests.test_checker import ACME, CH_ACME, add_firm, firm, page, web  # noqa: F401


def _site_like(title, footer=""):
    def one(v):
        v = v.replace("Acme Block Management | Block managers in Hackney", title)
        v = v.replace("Independent block management and RTM managing agent in East London.", title)
        v = v.replace("<h1>Block management for leaseholders</h1>", f"<h1>{title}</h1>")
        return v.replace("</footer>", footer + "</footer>")
    return {k: one(v) for k, v in ACME.items()}


def _verified(ctx, name, domain, **kw):
    fid = add_firm(ctx, name, domain)
    cols = {"status": "verified", "segment": "core", "firm_type": "letting agent that manages property", "score": 0.5,
            "channel": "form", **kw}
    ctx.db.execute(f"UPDATE firms SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), fid))
    return fid


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(RJ, "settings", lambda ctx: {"on": True, "per_hour": 200})


@pytest.fixture
def firms(ctx, web):
    web["sites"]["tablerent.uk"] = _site_like("Office cleaning London | Table Rent")
    web["sites"]["gpeers.com"] = _site_like("GP Properties | Find out what your property is worth to us",
                                            "<p>Led by Garrett Peers, 3a Iona Crescent, Dublin 9, D09 HR90</p>")
    web["sites"]["acme.co.uk"] = ACME
    web["sites"]["atlascap.co.uk"] = page(        # live: ATLAS CAPITAL PARTNERS LTD (board BUG QUEUE) - lends, invests
        "Atlas Capital Partners | Private equity and development finance",
        "<h1>Capital partners for property developers</h1><p>We provide bridging loans and development finance and "
        "invest alongside our clients. Registered office: 10 Mare Street, London E8 1AA.</p>")
    web["sites"]["contacted.co.uk"] = _site_like("Office cleaning London | Contacted Cleaning")
    web["sites"]["rays.co.uk"] = _site_like("Office cleaning London | Ray's past firm")
    web["ch"]["08123456"] = CH_ACME
    f = {"clean": _verified(ctx, "TABLE RENT LIMITED", "tablerent.uk", firm_type="property management firm"),
         "abroad": _verified(ctx, "G PEERS PROPERTY LTD", "gpeers.com", segment="event_driven",
                             firm_type="probate solicitor"),
         "block": _verified(ctx, "ACME BLOCK MANAGEMENT LTD", "acme.co.uk", firm_type="block manager"),
         "finance": _verified(ctx, "ATLAS CAPITAL PARTNERS LTD", "atlascap.co.uk", segment="event_driven",
                              firm_type="insurance broker"),
         "contacted": _verified(ctx, "CONTACTED CLEANING LTD", "contacted.co.uk"),
         "rays": _verified(ctx, "RAYS CLEANING LTD", "rays.co.uk", source="forms_used")}
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                   (f["contacted"], "form", "first", "x", "sent", "2026-12-15 10:00:00"))
    return f


def test_switched_off_by_default_nothing_changes(ctx, firms, monkeypatch):
    # live config switched ON 16 Dec ~03:45 UTC (lead read the dry run: 20 drops, all right); unset still means off
    base = ctx.limits

    class _Unset:                                                       # checker.rejudge not set at all
        def get(self, *k, default=None):
            return {} if k == ("checker", "rejudge") else base.get(*k, default=default)

        def __getattr__(self, name):
            return getattr(base, name)
    monkeypatch.setattr(ctx, "limits", _Unset())
    assert RJ.settings(ctx) == {"on": False, "per_hour": 200}
    assert RJ.run(ctx) is None
    assert all(firm(ctx, i)["status"] == "verified" for i in firms.values())


def test_clear_rejects_are_taken_out_logged_and_marked(ctx, firms, on):
    res = RJ.run(ctx)
    assert res["looked"] == 4, res                                     # never the contacted one or Ray's own firm
    st = {k: firm(ctx, i)["status"] for k, i in firms.items()}
    assert st == {"clean": "rejected", "abroad": "rejected", "block": "verified", "finance": "rejected",
                  "contacted": "verified", "rays": "verified"}, st
    assert firm(ctx, firms["clean"])["reject_reason"].startswith("cleaning company")
    assert firm(ctx, firms["abroad"])["reject_reason"].startswith("based abroad")
    assert "finance / investment" in firm(ctx, firms["finance"])["reject_reason"]
    assert res["rules"] == {"not_property": 1, "abroad": 1, "finance_only": 1}, res["rules"]
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='rejected' AND source='rejudge' AND firm_id=?",
                               (firms["clean"],))["data"])
    assert ev["rule"] == "not_property" and ev["was"]["status"] == "verified" and ev["was"]["channel"] == "form"
    assert ctx.db.kv_get(f"{RJ.KV}{firms['block']}") == "kept" and ctx.db.kv_get(f"{RJ.KV}{firms['clean']}") == "dropped"
    assert ctx.db.kv_get(RJ.DONE)                                      # fewer than one batch: finished
    assert RJ.run(ctx) is None                                         # once per version


def test_trickle_respects_the_hourly_pace(ctx, firms, monkeypatch):
    monkeypatch.setattr(RJ, "settings", lambda ctx: {"on": True, "per_hour": 2})
    assert RJ.run(ctx)["looked"] == 2 and not ctx.db.kv_get(RJ.DONE)
    assert RJ.run(ctx)["looked"] == 2
    assert RJ.run(ctx)["looked"] == 0 and ctx.db.kv_get(RJ.DONE)


def test_a_dry_run_changes_nothing(ctx, firms):
    res = RJ.run(ctx, apply=False)
    assert res["dropped"] == 3 and all(firm(ctx, i)["status"] == "verified" for i in firms.values())
    assert not ctx.db.kv_get(f"{RJ.KV}{firms['clean']}")


def test_undo_puts_them_back(ctx, firms, on):
    RJ.run(ctx)
    assert RJ.undo(ctx, apply=False) == {"found": 3, "restored": 0}
    assert firm(ctx, firms["clean"])["status"] == "rejected"           # dry run first
    assert RJ.undo(ctx, rule="abroad", apply=True)["restored"] == 1
    assert firm(ctx, firms["abroad"])["status"] == "verified" and firm(ctx, firms["clean"])["status"] == "rejected"
    assert RJ.undo(ctx, apply=True)["restored"] == 2
    assert all(firm(ctx, i)["status"] == "verified" for i in firms.values())


def test_a_firm_contacted_meanwhile_is_never_dropped(ctx, firms, on, monkeypatch):
    real = RJ.verdict

    def verdict(c, f, site):                       # the forms lane writes to it while the re-judge is reading its site
        c.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                     (f["id"], "form", "first", "x", "sent", "2026-12-16 10:00:00"))
        return real(c, f, site)
    monkeypatch.setattr(RJ, "verdict", verdict)
    res = RJ.run(ctx)
    assert res["dropped"] == 0 and firm(ctx, firms["clean"])["status"] == "verified"


def test_the_checker_and_the_rejudge_share_one_firm_type_decision(ctx, firms):
    from leadbot.checker import firm_types
    v, skip, kept = firm_types.judged(ctx, "ACME BLOCK MANAGEMENT LTD", "Block managers in Hackney", "block management",
                                      {"acme.co.uk"})
    assert not v.drop and skip == set() and kept == []


def test_read_only_report(monkeypatch):
    rows = [{"id": i, "name": n, "domain": d, "segment": "core", "firm_type": "property management firm",
             "postcode": None, "company_no": None, "website": f"https://{d}/", "source": "x", "status": "verified"}
            for i, (n, d) in enumerate([("TABLE RENT LIMITED", "tablerent.uk"), ("ACME BLOCK MANAGEMENT LTD", "acme.co.uk"),
                                         ("NOCACHE LTD", "nocache.co.uk")], 1)]
    sites = {"tablerent.uk": SimpleNamespace(pages=[1], strong="Office cleaning London", scan="", postcodes=[],
                                             domains={"tablerent.uk"}),
             "acme.co.uk": SimpleNamespace(pages=[1], strong="Block managers in Hackney", scan="", postcodes=["E8 1AA"],
                                           domains={"acme.co.uk"}),
             "nocache.co.uk": SimpleNamespace(pages=[], strong="", scan="", postcodes=[], domains=set())}
    import leadbot.tools.reject_sample as R
    monkeypatch.setattr(R, "_setup", lambda a: (None, None, None, [], {}))
    monkeypatch.setattr(R, "build_site", lambda fetcher, f: sites[f["domain"]])
    monkeypatch.setattr(RJ, "candidates", lambda db, limit=None, skip_done=True: rows)
    monkeypatch.setattr(RJ, "_live_tunables", lambda db: {})
    monkeypatch.setattr(RJ, "_on_fixflo", lambda db, f: False)
    out = RJ.report(SimpleNamespace(limit=10, examples=20, db=None, cache=None))
    assert "3 verified firms nobody has contacted; 1 have no pages" in out and "would drop 1" in out
    assert "By rule: not_property 1" in out and "TABLE RENT LIMITED" in out and "ACME" not in out
