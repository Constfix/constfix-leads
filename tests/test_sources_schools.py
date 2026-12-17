"""SOURCES 17 Dec: DfE schools register (GIAS, as republished by planning.data.gov.uk under OGL) -> independent schools
(+ academies on a second switch) near London, their own website -> the checker. OFF by default in config/limits.yaml;
one firm per website; nothing personal is read or stored; the dry run stores nothing and prints domains only."""
from pathlib import Path

import httpx
import yaml

from deploy.updater import core
from leadbot.checker import records
from leadbot.finder import schools as S
from tests.test_finder_supply import mock

HEAD = ["dataset", "end-date", "entity", "entry-date", "geometry", "name", "organisation-entity", "point", "prefix",
        "reference", "start-date", "typology", "educational-establishment-number", "educational-establishment-status",
        "educational-establishment-type", "local-authority-district", "notes", "school-capacity", "uprn", "ward",
        "website-url"]


def row(ref, name, typ="11", status="1", lad="E09000007", point="POINT(-0.1426 51.5390)", web="http://www.{s}.org.uk",
        cap="300", end=""):
    slug = name.lower().replace(" ", "").replace("'", "")
    return ["educational-establishment", end, "31" + ref, "2024-07-18", "", name, "600012", point, "", ref, "",
            "geography", "6005", status, typ, lad, "", cap, "", "E05000001", web.format(s=slug)]


ROWS = [row("100001", "Camden Prep School"),                                            # kept (London borough)
        row("100002", "Closed Hall School", status="2"),                               # closed
        row("100003", "Elm Community Primary", typ="01"),                              # council-maintained
        row("100004", "Leeds Grammar School", lad="E08000035", point="POINT(-1.5491 53.8008)"),   # far away
        row("100005", "Surrey Hills School", lad="E07000209", point="POINT(-0.5704 51.2362)"),    # Guildford ~43 km
        row("100006", "Facebook Only School", web="https://www.facebook.com/fbonly"),  # not its own site
        row("100007", "Group Junior School", web="https://www.groupschools.co.uk", cap="200"),
        row("100008", "Group Senior School", web="https://www.groupschools.co.uk/senior", cap="900"),
        row("100009", "Hackney Academy", typ="34", lad="E09000012", point="POINT(-0.0553 51.5450)",
            web="https://www.hackneyacademy.org.uk"),
        row("100012", "Islington Academy", typ="35", lad="E09000019", web="https://islingtonacademy.islington.sch.uk"),
        row("100010", "Ended School", end="2025-08-31"),
        row("100011", "No Website School", web="")]


def csv_bytes(rows) -> bytes:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEAD)
    w.writerows(rows)
    return buf.getvalue().encode()


class Lim:
    def __init__(self, base, over):
        self.base, self.over = base, over

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "schools"):
            return self.over
        return self.base.get(*keys, default=default)


def _file(tmp_path) -> Path:
    p = tmp_path / "establishments.csv"
    p.write_bytes(csv_bytes(ROWS))
    return p


def test_on_in_limits_and_off_means_nothing_is_fetched(ctx):
    live = yaml.safe_load(Path("config/limits.yaml").read_text())["finder"]["schools"]
    assert live["enabled"] is True and live["academies"] is True     # SOURCES-ON: Ray 17 Dec 14:26 UK 'switch on'
    assert S.enabled(ctx) is True
    ctx.limits = Lim(ctx.limits, {"enabled": False, "academies": False})
    seen = []
    mock(ctx, lambda req: seen.append(str(req.url)) or httpx.Response(404))
    assert S.enabled(ctx) is False and S.run(ctx) == {"enabled": False} and seen == []
    assert S.pending(ctx) is False


def test_filters_keep_open_independent_schools_near_london_one_per_website(ctx, tmp_path):
    counts, by_kind = [0] * len(S.STEPS), {}
    kept = S.read(_file(tmp_path), {**S.cfg(ctx), "academies": False}, counts, by_kind)   # (limits: academies on)
    assert [k["name"] for k in kept] == ["Group Senior School", "Camden Prep School", "Surrey Hills School"]
    assert [k["domain"] for k in kept] == ["groupschools.co.uk", "camdenprepschool.org.uk", "surreyhillsschool.org.uk"]
    assert by_kind == {"independent": 3} and counts[0] == len(ROWS)
    surrey = kept[-1]
    assert 35 < surrey["km"] < 50 and surrey["kind"] == "independent" and surrey["type_code"] == "11"
    assert counts[1] == len(ROWS) - 2                       # closed + ended out
    with_academies = S.read(_file(tmp_path), {**S.cfg(ctx), "academies": True})
    assert "Hackney Academy" in [k["name"] for k in with_academies]
    assert next(k for k in with_academies if k["name"] == "Hackney Academy")["kind"] == "academy"
    skipped = {}
    S.read(_file(tmp_path), {**S.cfg(ctx), "academies": True}, skipped=skipped)
    assert skipped["public-body domain (.sch.uk / .gov.uk: never added)"] == 1      # Islington Academy
    assert skipped["not its own site (social page / directory / blocked)"] == 1     # the Facebook page


def test_a_person_column_is_never_read_even_if_configured(ctx):
    ctx.limits = Lim(ctx.limits, {"columns": {"head_teacher": ["headteacher-name"]}})
    assert "head_teacher" not in S.cfg(ctx)["columns"] and "web" in S.cfg(ctx)["columns"]


def fake_download(monkeypatch, body: bytes, seen: list):
    """rf.download (robots.txt, honest user agent, ETag) is tested with the other register files; here: its answer."""
    def dl(ctx, url, dest, source, max_bytes, kv_prefix=None, force=False):
        seen.append((url, source, kv_prefix))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        return dest, f"{len(body):,} bytes"
    monkeypatch.setattr(S.rf, "download", dl)


def test_switched_on_it_downloads_the_register_and_adds_firms_nearest_first(ctx, tmp_path, monkeypatch):
    seen = []
    fake_download(monkeypatch, _file(tmp_path).read_bytes(), seen)
    ctx.limits = Lim(ctx.limits, {"enabled": True})
    out = S.run(ctx)
    assert seen == [(S.FILE_URL, "schools", "schools:file")]
    assert out["load"]["kept"] == 3 and out["adds"]["added"] == 3
    firms = ctx.db.all("SELECT * FROM firms WHERE source='schools' ORDER BY id")
    assert [f["domain"] for f in firms] == ["groupschools.co.uk", "camdenprepschool.org.uk", "surreyhillsschool.org.uk"]
    f = firms[0]
    assert (f["segment"], f["firm_type"], f["keyword"]) == ("operators", S.FIRM_TYPE, "schools:independent")
    assert f["phones"] is None and f["company_no"] is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM schools_register WHERE kind='academy'") == 0   # academies switch off
    assert "Open Government Licence" in ctx.db.one("SELECT data FROM events WHERE type='schools_added'")["data"]
    assert S.pending(ctx) is False                          # all done: each school is added at most once
    assert S.run(ctx)["load"] is None and len(seen) == 1    # not due again for refresh_days
    assert not list((tmp_path / "run" / "schools").glob("*.csv"))    # the file is not kept


def test_academies_only_with_their_own_switch(ctx, tmp_path, monkeypatch):
    fake_download(monkeypatch, _file(tmp_path).read_bytes(), [])
    ctx.limits = Lim(ctx.limits, {"enabled": True, "academies": True})
    S.run(ctx)
    f = ctx.db.one("SELECT * FROM firms WHERE source='schools' AND domain='hackneyacademy.org.uk'")
    assert f is not None and f["firm_type"] == S.ACADEMY_TYPE
    assert ctx.db.one("SELECT 1 FROM firms WHERE domain LIKE '%.sch.uk'") is None


def test_the_dry_run_counts_prints_domains_only_and_stores_nothing(ctx, tmp_path):
    ctx.limits = Lim(ctx.limits, {"enabled": False, "academies": False})     # (the dry run is read before switching on)
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES "
                   "('Camden Prep', 'camdenprepschool.org.uk', 'https://camdenprepschool.org.uk/', 'brave', 'found')")
    lines = []
    res = S.measure(ctx, out=lines.append, path=_file(tmp_path))
    text = "\n".join(lines)
    assert S.ACK in lines[0] and "enabled = False" in lines[0]
    assert res["independent"]["kept"] == 3 and res["independent + academies"]["kept"] == 4
    assert "already a firm (same website): 1; NEW firms: 2; expected form-capable at 13.7%: ~0" in text
    assert "NEW firms: 3" in text                            # with academies
    sample = [ln.strip() for ln in lines[lines.index(next(ln for ln in lines if ln.startswith("sample"))) + 1:]]
    assert sample and all(" | " in s and " " not in s.split(" | ")[0] for s in sample)
    assert "Group Senior School" not in "\n".join(sample)    # domains, not names
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='schools_register'") is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE source='schools'") == 0


def test_the_register_is_the_official_record_of_the_type(ctx):
    firm = {"id": None, "source": "schools", "name": "Camden Prep School", "firm_type": S.FIRM_TYPE}
    seg, ft, why = records.record_segment(ctx, firm)
    assert (seg, ft) == ("operators", S.FIRM_TYPE) and "Department for Education" in why
    assert records.record_segment(ctx, {**firm, "source": "brave"}) is None


def test_point_and_distance():
    assert S.point_of("POINT(-0.09454 51.519149)") == (51.519149, -0.09454) and S.point_of("") is None
    assert S.km_from_centre(51.5074, -0.1278) < 0.01 and 270 < S.km_from_centre(53.8008, -1.5491) < 280


def test_allowlist_and_job(ctx):
    cmds = core.parse_request("leadbot finder.schools --report\nleadbot finder.schools --measure\n")
    assert [c.args for c in cmds] == [["finder.schools", "--report"], ["finder.schools", "--measure"]]
    from leadbot.main import jobs
    assert {x.name: x for x in jobs(ctx)}["schools"].lane == "find"
