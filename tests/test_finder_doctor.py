"""ch_bulk.next_batch (agent 11's speed fix) = the sorted query; finder doctor; directory company numbers."""
import json
import random

from leadbot.finder import ch_bulk, health
from leadbot.finder.doctor import report
from leadbot.finder.store import Store, norm_company_no

ORIG = ("SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' AND k.query='bulk:'||b.sic||' '||b.area "
        "WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 AND b.segment NOT IN ({}) "
        "ORDER BY b.score*COALESCE(k.weight,1) DESC, b.company_no LIMIT ?")


def test_next_batch_equals_the_sorted_query(ctx):
    ch_bulk.ensure_table(ctx)
    rnd = random.Random(7)
    sics = {"68320": "core", "68310": "core", "74909": "finders", "55900": "operators", "98000": "core"}
    areas = ["E", "SE", "KT", "HA", "RG", None]
    rows = []
    for i in range(3000):
        sic = rnd.choice(list(sics))
        rows.append((f"{i:08d}", f"Firm {i}", sic, sics[sic], rnd.choice(areas), rnd.randint(1, 5),
                     rnd.choice(["new", "new", "new", "done"])))
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state) "
                            "VALUES (?,?,?,?,?,?,?)", rows)
    for q, w, ret in (("bulk:68320 E", 1.6, 0), ("bulk:74909 SE", 0.4, 0), ("bulk:68310 KT", 0, 0),
                      ("bulk:55900 HA", 2.0, 1), ("bulk:98000 RG", 1.1, 0)):
        ctx.db.execute("INSERT INTO keywords(query, segment, area, source, weight, retired) VALUES (?,?,?,?,?,?)",
                       (q, "core", None, "ch_bulk", w, ret))
    for off in (["operators"], ["operators", "finders"], [], ["-"]):
        o = [x for x in off if x != "-"] or ["-"]
        for limit in (1, 48, 500):
            want = [r["company_no"] for r in ctx.db.all(ORIG.format(",".join("?" * len(o))), (*o, limit))]
            assert [r["company_no"] for r in ch_bulk.next_batch(ctx.db, off, limit)] == want, (off, limit)
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE type='index' AND name='ch_bulk_pick'")


def test_doctor_report(ctx):
    text = report(ctx)                                    # empty bot: still a full report, no crash
    for part in ("FINDER DOCTOR", "Pipeline:", "Source", "Bulk file:", "OpenStreetMap:", "Brave free searches:",
                 "Top keywords"):
        assert part in text, part
    ctx.tunables.set(["sources"], {"ch_bulk": 1.5, "osm": 0.3, "directories": 0}, "test")
    ctx.db.kv_set("source_backoff:osm", json.dumps({"from": 0.6, "to": 0.3, "why": "errors in 5 of 6 runs"}))
    ctx.db.log_event("source_error", source="osm", data={"endpoint": "x", "status": 502, "error": "at capacity"})
    health.record_run(ctx, "osm", 3.0, True, 0)
    ch_bulk.ensure_table(ctx)
    ctx.db.kv_set("ch_bulk_load", json.dumps({"snapshot": "2026-12-01", "urls": ["a", "b", "c"], "part": 1,
                                              "row": 120000, "kept": 900, "seconds": 400}))
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, channel, form_notes, keyword) "
                   "VALUES ('Alder Lettings','alder.co.uk','https://alder.co.uk/','ch_bulk','verified','form','{}',"
                   "'bulk:68320 E')")
    ctx.db.execute("INSERT INTO keywords(query, segment, source, weight, found, verified) VALUES "
                   "('bulk:68320 E','core','ch_bulk',1.0,10,4)")
    text = report(ctx)
    assert "backed off from 0.6: errors in 5 of 6 runs" in text and "at capacity" in text
    assert "LOADING 2026-12-01 part 2/3 row 120000 kept 900" in text
    assert "bulk:68320 E" in text and "form-ready 1" in text
    osm_line = next(line for line in text.splitlines() if line.startswith("osm"))
    assert "1/1" in osm_line                                 # runs / errors today


def test_directory_company_number_evidence(ctx):
    st = Store(ctx)
    fid = st.add(name="Alder Block Management Ltd", website="https://alderbm.co.uk/", source="directory:tpo",
                 keyword="https://www.tpos.co.uk/find-a-member?location=E8", company_no="8123456")
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert f["company_no"] == "08123456"
    ev = json.loads(f["corporate_evidence"])
    assert ev["from"] == "directory:tpo" and ev["company_no"] == "08123456" and "tpos" in ev["listing"]
    assert st.add(name="Birch Lettings", website="https://birch.co.uk/", source="ch_bulk",
                  company_no="08123456") is None                                     # same company number
    g = st.add(name="Cedar Lettings", website="https://cedar.co.uk/", source="ch_bulk", company_no="SC 12345")
    gf = ctx.db.one("SELECT * FROM firms WHERE id=?", (g,))
    assert gf["company_no"] == "SC012345" and gf["corporate_evidence"] is None        # only directory listings
    assert norm_company_no("not a number") is None and norm_company_no("OC301234") == "OC301234"
