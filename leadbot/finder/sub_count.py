"""Read-only dry-run count for the contractor (subcontract) lane - R2 round 7 card A (lane OFF; Ray decides).

The Companies House snapshot (BasicCompanyData, ~7 ZIP parts) streamed with the built-OFF lane's own rules -
ch_bulk.keep() with only the contractor codes (SIC 81100 / 43999 / 43390 / 43290, finder.companies_house.
SUBCONTRACT_SIC): active, registered office in our postcode areas, a maintenance / FM contractor name (guess.relevance
SUB rules), accounts larger than micro, 2+ years old. NOTHING goes into ch_bulk or firms and nobody is contacted: the
kept rows and the counts are kept in one file under the data folder (ch_bulk/sub_count.json) for the summary.

    python -m leadbot.finder.sub_count --part N       one part of the latest snapshot (0..), resumable, <= ~8 min
    python -m leadbot.finder.sub_count --summary      totals per SIC / area / accounts + what we already know
                                                      (+ card B: companies in MK / BN / CT / CO that would pass our
                                                      CURRENT codes if those areas were ours - counted only)
    python -m leadbot.finder.sub_count --sample 30    the free website finder on a random 30 kept rows (robots,
                                                      time box; nothing stored) -> hit rate, form signs -> estimate
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sys
import time
import zipfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import httpx

from . import ch_bulk, guess
from . import companies_house as chm

BUDGET_S = 480
SUB_ONLY = {code: ch_bulk.SUB_SEGMENT for code in chm.SUBCONTRACT_SIC}
# R2 round 7 card B (Ray decides; NOT added): postcode areas in Ray's own counties the finder leaves out. Counted in
# the same pass: companies there that would pass our CURRENT codes and rules if the area were ours.
EXTRA_AREAS = ("MK", "BN", "CT", "CO")
_IN_AREA_PC = "E1 1AA"          # stands in for the postcode so keep() judges everything but the area


def _work(ctx) -> Path:
    p = Path(ctx.settings.data_dir) / "ch_bulk"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _state(ctx) -> dict:
    f = _work(ctx) / "sub_count.json"
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def _save(ctx, st: dict) -> None:
    (_work(ctx) / "sub_count.json").write_text(json.dumps(st))


def _download(ctx, url: str, dest: Path) -> bool:
    """The part to a scratch file (no events, no database)."""
    try:
        with ctx.fetcher.client.stream("GET", url, timeout=httpx.Timeout(60.0, read=300.0)) as r:
            if r.status_code != 200:
                return False
            size = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    size += len(chunk)
                    if size > ch_bulk.MAX_PART_BYTES:
                        return False
                    f.write(chunk)
        return True
    except httpx.HTTPError:
        return False


def count_zip(path: Path, snap_day: date, start_row: int = 0, deadline: float | None = None) -> dict:
    """Stream one part with the contractor lane's rules. -> {'rows', 'next_row', 'finished', 'kept': [records]}.
    A kept record says whether the company also passes our CURRENT codes (it would be found anyway)."""
    ours = ch_bulk.wanted_codes()
    out = {"rows": 0, "next_row": start_row, "finished": False, "kept": [], "extra": []}
    idx = 0
    with zipfile.ZipFile(path) as zf:
        for member in sorted(m for m in zf.namelist() if m.lower().endswith(".csv")):
            with zf.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""))
                header = [h.strip() for h in next(reader, [])]
                for values in reader:
                    if idx < start_row:
                        idx += 1
                        continue
                    if deadline is not None and idx % 5000 == 0 and idx > start_row and time.monotonic() > deadline:
                        out["next_row"] = idx
                        return out
                    idx += 1
                    out["rows"] += 1
                    row = dict(zip(header, values))
                    area = ch_bulk.area_of(row.get("RegAddress.PostCode"))
                    if area in EXTRA_AREAS:                  # card B: would it pass if the area were ours?
                        b = ch_bulk.keep({**row, "RegAddress.PostCode": _IN_AREA_PC}, ours, snap_day)
                        if b and b["company_no"]:
                            out.setdefault("extra", []).append({"company_no": b["company_no"], "name": b["name"],
                                                                "sic": b["sic"], "area": area,
                                                                "postcode": row.get("RegAddress.PostCode") or "",
                                                                "incorporated": b["incorporated"]})
                    rec = ch_bulk.keep(row, SUB_ONLY, snap_day)
                    if rec and rec["company_no"]:
                        also = ch_bulk.keep(row, ours, snap_day) is not None
                        out["kept"].append({k: rec[k] for k in ("company_no", "name", "sic", "area", "post_town",
                                                                "postcode", "accounts", "incorporated")} |
                                           {"also_ours": also})
    out["next_row"], out["finished"] = idx, True
    return out


def run_part(ctx, part: int, budget_s: float = BUDGET_S, parts=None) -> dict:
    """One part of the latest snapshot (resumable within the same snapshot). Nothing stored but the scratch file."""
    t0 = time.monotonic()
    found = parts or ch_bulk.latest_parts(ctx)
    if not found:
        return {"error": "no snapshot found on the download page"}
    snap, urls = found
    if part >= len(urls):
        return {"error": f"the snapshot has {len(urls)} parts (0..{len(urls) - 1})"}
    st = _state(ctx)
    if st.get("snapshot") != snap:
        st = {"snapshot": snap, "parts_total": len(urls), "parts": {}, "kept": {}}
    ps = st["parts"].get(str(part)) or {"rows": 0, "next_row": 0, "finished": False}
    if ps.get("finished"):
        return {"part": part, **ps, "kept": len(st["kept"].get(str(part), [])), "note": "already counted"}
    tmp = _work(ctx) / "sub_count_part.zip"
    if st.get("file") != f"{snap}:{part}" or not tmp.exists() or tmp.stat().st_size == 0:
        if not _download(ctx, urls[part], tmp):
            return {"error": "download failed (try again)"}
        st["file"] = f"{snap}:{part}"
        _save(ctx, st)
    try:
        snap_day = datetime.strptime(snap, "%Y-%m-%d").date()
    except ValueError:
        snap_day = date.today()
    n = count_zip(tmp, snap_day, ps["next_row"], t0 + budget_s)
    ps = {"rows": ps["rows"] + n["rows"], "next_row": n["next_row"], "finished": n["finished"]}
    st["parts"][str(part)] = ps
    st["kept"][str(part)] = st["kept"].get(str(part), []) + n["kept"]
    st.setdefault("extra", {})[str(part)] = st.get("extra", {}).get(str(part), []) + n.get("extra", [])
    if n["finished"]:
        tmp.write_bytes(b"")
        st["file"] = ""
    _save(ctx, st)
    return {"part": part, **ps, "kept": len(st["kept"][str(part)]), "card_b": len(st["extra"][str(part)])}


def summary(ctx) -> list[str]:
    st = _state(ctx)
    if not st:
        return ["nothing counted yet: run --part 0 .. --part N first"]
    kept = [r for rows in st.get("kept", {}).values() for r in rows]
    done = sorted(int(p) for p, v in st.get("parts", {}).items() if v.get("finished"))
    rows = sum(v.get("rows", 0) for v in st.get("parts", {}).values())
    lines = [f"Contractor lane dry run (READ-ONLY; lane OFF) - snapshot {st.get('snapshot')}: parts counted "
             f"{len(done)}/{st.get('parts_total')} {done}; rows read {rows:,}",
             f"Kept with the lane's rules (active, our areas, maintenance / FM name, accounts > micro, 2+ years): "
             f"{len(kept):,} companies; {sum(r['also_ours'] for r in kept)} of them pass our current codes too"]
    by_sic = Counter(r["sic"] for r in kept)
    lines.append("By SIC: " + ", ".join(f"{k} {chm.SUBCONTRACT_SIC.get(k, k).split(' (')[0]}: {v}"
                                         for k, v in by_sic.most_common()))
    lines.append("By accounts: " + ", ".join(f"{k}: {v}" for k, v in Counter(r["accounts"] for r in kept).most_common()))
    lines.append("Top areas: " + ", ".join(f"{k} {v}" for k, v in Counter(r["area"] for r in kept).most_common(15)))
    db = ctx.db
    nos = [r["company_no"] for r in kept]
    known = with_site = in_bulk = 0
    has_bulk = bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'"))
    for i in range(0, len(nos), 500):
        chunk = nos[i:i + 500]
        ph = ",".join("?" * len(chunk))
        known += int(db.scalar(f"SELECT COUNT(DISTINCT company_no) FROM firms WHERE company_no IN ({ph})", chunk, 0) or 0)
        with_site += int(db.scalar(f"SELECT COUNT(DISTINCT company_no) FROM firms WHERE company_no IN ({ph}) AND "
                                   "COALESCE(website,'') != ''", chunk, 0) or 0)
        if has_bulk:
            in_bulk += int(db.scalar(f"SELECT COUNT(*) FROM ch_bulk WHERE company_no IN ({ph})", chunk, 0) or 0)
    lines.append(f"Already known (stored data): {known} as firms ({with_site} with a website), {in_bulk} in our bulk table")
    extra = [r for rows in st.get("extra", {}).values() for r in rows]
    if extra:
        lines.append(f"Card B (areas {', '.join(EXTRA_AREAS)} - NOT added; Ray decides): {len(extra):,} companies would "
                     f"pass our current codes and rules - by area " +
                     ", ".join(f"{k} {v}" for k, v in Counter(r["area"] for r in extra).most_common()) +
                     "; by SIC " + ", ".join(f"{k} {v}" for k, v in Counter(r["sic"] for r in extra).most_common(6)))
    smp = st.get("sample")
    if smp:
        n, hits, forms = smp["n"], smp["sites"], smp["form_signs"]
        rate = hits / n if n else 0.0
        form_share = forms / hits if hits else 0.0
        lines.append(f"Website sample ({n} random kept rows, free finder, nothing stored): {hits} sites "
                     f"({100 * rate:.0f}%), {forms} with a plain form sign (WordPress / CF7 / WPForms ..., no CAPTCHA "
                     f"sign), {smp.get('captcha', 0)} CAPTCHA signs")
        lines.append(f"Estimate: ~{round(len(kept) * rate):,} with a findable website, ~{round(len(kept) * rate * form_share):,} "
                     f"form-capable (sample rates x kept; the checker's real form-ready rate is lower - ~25% for our "
                     f"current sources)")
    else:
        lines.append("Website hit rate: run --sample 30 (a small sample, free finder)")
    return lines


def sample(ctx, n: int = 30) -> dict:
    """The free website finder on n random kept rows (seeded by the snapshot). Nothing stored but the counts."""
    from ..http import USER_AGENT
    st = _state(ctx)
    kept = [r for rows in st.get("kept", {}).values() for r in rows if not r.get("also_ours")]
    if not kept:
        return {"error": "nothing counted yet"}
    rows = random.Random(st.get("snapshot", "")).sample(kept, min(n, len(kept)))
    out = {"n": len(rows), "sites": 0, "form_signs": 0, "captcha": 0, "examples": []}
    for r in rows:
        try:
            g = guess.guess(ctx.fetcher.client, USER_AGENT, r["name"], r["company_no"], r["postcode"])
        except Exception:                                # noqa: BLE001 - one odd site never stops the sample
            continue
        if not g.site:
            continue
        out["sites"] += 1
        h = g.hints or {}
        if h.get("captcha"):
            out["captcha"] += 1
        elif any(h.get(k) for k in guess.FORM_HINTS):
            out["form_signs"] += 1
        if len(out["examples"]) < 8:
            out["examples"].append(f"{r['name']} ({r['sic']}, {r['area']}): {g.site} [{g.proof}]")
    st["sample"] = {k: v for k, v in out.items() if k != "examples"}
    _save(ctx, st)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Contractor (subcontract) lane: read-only dry-run count")
    ap.add_argument("--part", type=int)
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--sample", type=int)
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    if a.part is not None:
        print(json.dumps(run_part(ctx, a.part)))
    if a.sample:
        res = sample(ctx, a.sample)
        print(json.dumps({k: v for k, v in res.items() if k != "examples"}))
        for e in res.get("examples", []):
            print("  " + e)
    if a.summary or (a.part is None and not a.sample):
        print("\n".join(summary(ctx)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
