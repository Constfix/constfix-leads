"""Synthetic data at production scale + timings of the hot paths (agent 11, 15 Dec).

    python -m leadbot.tools.scale [--scale 1.0] [--keep DIR]

scale 1.0 = 100k firms, 1M events, 50k messages, 300k ch_bulk rows, 15k contact_history rows, 60k kv rows.
Everything is generated in a temp data dir (never touches /data). Prints a timing table (ms) for each hot path.
The same generator is used by tests/test_scale.py at a small scale.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import statistics
import string
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = {"firms": 100_000, "events": 1_000_000, "messages": 50_000, "replies": 5_000, "ch_bulk": 300_000,
        "contact_history": 15_000, "kv_try": 20_000, "keywords": 5_000, "supp_domain": 3_000, "supp_name": 600,
        "supp_email": 500, "contacts": 60_000, "spend": 10_000, "placement": 2_000, "ray_queue": 2_000}

WORDS = ("acme bramley cedar dalton elmwood fairfax granby harlow ivy jasper kensal linden marlow northgate "
         "oakwood parkside quayside regent sterling thames upton vale westbury york zenith ashdown beacon "
         "carlton derwent eastgate fleet grove hampton kingsley lancaster mayfair newbury orchard pembroke "
         "richmond stanford tudor victoria warwick windsor").split()
KINDS = ("Block Management", "Property Management", "Lettings", "Estates", "Residential", "Managing Agents",
         "Fire Safety", "Surveyors", "Loss Assessors", "Homes")
TOWNS = ("Hackney", "Islington", "Croydon", "Barnet", "Ealing", "Watford", "Reading", "Guildford", "Romford",
         "Harrow", "Bromley", "Camden", "Southwark", "Lambeth", "Luton", "Slough")
EVENT_TYPES = (("send_gate", 30), ("found", 10), ("verified", 6), ("rejected", 8), ("form_skipped", 6),
               ("website_guessed", 6), ("form_sent", 4), ("forms_run", 2), ("duplicate_skipped", 4),
               ("check_requeued", 1), ("source_error", 1), ("message_blocked", 2), ("ch_bulk_run", 1),
               ("form_dry_run", 4), ("dup", 1), ("placement_send_error", 0.2), ("job_failed", 0.2),
               ("brain_weekly", 0.01), ("form_given_up", 1), ("form_sent_unconfirmed", 1), ("hygiene_run", 0.05),
               ("deliverability_check", 0.05), ("opt_out", 0.1), ("approved", 0.05))
REPLY_CATS = (("autoack", 40), ("newsletter", 10), ("ooo", 8), ("bounce", 6), ("other", 8), ("keep_on_file", 6),
              ("interested", 5), ("certs", 5), ("price", 4), ("stop", 4), ("job", 2), ("approved", 1),
              ("complaint", 0.5), ("question", 3))
SEGMENTS = (("core", 60), ("finders", 20), ("event_driven", 8), ("operators", 7), ("sellers", 5))
SOURCES = (("ch_bulk", 40), ("companies_house", 20), ("osm", 10), ("directory:tpi", 5), ("brave", 5),
           ("forms_used", 1), ("places", 2))
FIRM_STATUS = (("found", 25), ("rejected", 40), ("verified", 15), ("contacted", 14), ("dup", 3), ("replied", 1),
               ("dnc", 1), ("approved", 0.3), ("excluded", 0.4), ("checking", 0.3))


def _pick(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.random() * total
    for v, w in pairs:
        x -= w
        if x <= 0:
            return v
    return pairs[-1][0]


def _ts(rng, now: datetime, days: int) -> str:
    return (now - timedelta(seconds=rng.randrange(days * 86400))).strftime("%Y-%m-%d %H:%M:%S")


def _name(rng) -> str:
    return f"{rng.choice(WORDS).title()} {rng.choice(WORDS).title()} {rng.choice(KINDS)} Ltd"


def generate(db_path: str | Path, scale: float = 1.0, seed: int = 7, now: datetime | None = None) -> dict:
    """Fill an EXISTING bot database (schema already created by DB()) with synthetic rows. Returns row counts."""
    rng = random.Random(seed)
    now = now or datetime.now(timezone.utc)
    n = {k: max(1, int(v * scale)) for k, v in BASE.items()}
    c = sqlite3.connect(str(db_path), isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=OFF")
    c.execute("BEGIN")
    # ---------------- firms
    firms = []
    domains = []
    for i in range(1, n["firms"] + 1):
        name = _name(rng)
        dom = f"{name.split()[0].lower()}{name.split()[1].lower()}{i}.co.uk"
        domains.append(dom)
        st = _pick(rng, FIRM_STATUS)
        ch = _pick(rng, (("form", 45), ("email", 40), ("none", 15))) if st in ("verified", "contacted",
                                                                               "replied", "approved") else None
        captcha = rng.random() < 0.2
        notes = json.dumps({"captcha": captcha, "usable": not captcha, "form_kind": "general"}) if ch == "form" else None
        src = _pick(rng, SOURCES)
        seg = _pick(rng, SEGMENTS)
        firms.append((i, name, dom, f"https://{dom}/", seg, "managing agent", rng.choice(TOWNS),
                      f"E{rng.randrange(1, 20)} {rng.randrange(1, 9)}AA", src,
                      f"sic:68320 {rng.choice(TOWNS)}" if src.startswith("c") else f"{seg} kw {rng.randrange(200)}",
                      f"{rng.randrange(10**7, 10**8)}", "ltd", 1 if rng.random() < 0.9 else None, st,
                      "no target segment fit" if st == "rejected" else None, round(rng.random(), 3), ch,
                      f"{name.split()[0]} manages {rng.randrange(5, 300)} blocks" if st != "found" else None,
                      "We manage blocks." if st != "found" else None, f"https://{dom}/about" if st != "found" else None,
                      f"https://{dom}/contact" if ch == "form" else None, notes,
                      _ts(rng, now, 120), _ts(rng, now, 60), _ts(rng, now, 60) if st != "found" else None))
    c.executemany("INSERT INTO firms(id,name,domain,website,segment,firm_type,area,postcode,source,keyword,company_no,"
                  "company_type,is_corporate,status,reject_reason,score,channel,fact_text,fact_quote,fact_url,form_url,"
                  "form_notes,created_at,updated_at,checked_at) VALUES (" + ",".join("?" * 25) + ")", firms)
    contacted = [f[0] for f in firms if f[13] in ("contacted", "replied", "approved", "dnc", "dup")]
    # ---------------- contacts
    rows = []
    for k in range(n["contacts"]):
        fid = rng.randrange(1, n["firms"] + 1)
        rows.append((fid, f"{rng.choice(['info', 'office', 'jane', 'tom', 'lettings'])}{k}@{domains[fid - 1]}",
                     f"https://{domains[fid - 1]}/contact", "own_site", 1, 1, "good"))
    c.executemany("INSERT INTO contacts(firm_id,email,source_url,source_kind,published_on_own_site,mx_ok,verify_status) "
                  "VALUES (?,?,?,?,?,?,?)", rows)
    # ---------------- messages
    rows = []
    for k in range(1, n["messages"] + 1):
        fid = rng.choice(contacted) if contacted and rng.random() < 0.85 else rng.randrange(1, n["firms"] + 1)
        chn = "form" if rng.random() < 0.8 else "email"
        st = _pick(rng, (("sent", 70), ("dry_run", 10), ("blocked", 8), ("failed", 6), ("drafted", 4),
                         ("sending", 0.5)))
        sent_at = _ts(rng, now, 60) if st in ("sent", "failed", "sending") else None
        token = "CF" + "".join(rng.choice("0123456789ABCDEF") for _ in range(10))
        body = (f"Hello,\n\nI saw that Firm {fid} manages 40 blocks. I'm Ray from ConstFix Ltd, a London repairs "
                f"and maintenance contractor. Could we be added to your approved contractor list?\n\nRef {token}\n\n"
                "If you'd rather not hear from us, just reply 'no thanks'.\n\nKind regards,\nRay")
        rows.append((k, fid, chn, _pick(rng, (("first", 60), ("rotation", 30), ("followup", 8), ("prospect", 2))),
                     f"https://{domains[fid - 1]}/contact" if chn == "form" else "sales@constfix.co.uk",
                     "Repairs contractor", body, f"form-approved-{rng.randrange(1, 4)}", st,
                     "sent_unconfirmed: no message" if st == "sent" and rng.random() < 0.1 else None,
                     f"<{token.lower()}@constfix.co.uk>" if chn == "email" else None, _ts(rng, now, 60), sent_at))
    c.executemany("INSERT INTO messages(id,firm_id,channel,kind,mailbox,subject,body,variant,status,blocked_reason,"
                  "message_id_header,created_at,sent_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    # ---------------- replies
    rows = []
    for k in range(n["replies"]):
        fid = rng.choice(contacted) if contacted else 1
        rows.append((fid, rng.randrange(1, n["messages"] + 1), "sales@constfix.co.uk", str(k), f"<r{k}@x>",
                     f"someone@{domains[fid - 1]}", "Re: Repairs", "Thanks", _pick(rng, REPLY_CATS), 1,
                     _ts(rng, now, 60)))
    c.executemany("INSERT INTO replies(firm_id,message_id,mailbox,imap_uid,rfc_message_id,from_addr,subject,snippet,"
                  "category,handled,received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # ---------------- suppression
    rows = [("domain", f"supp{k}.co.uk", "exclude list", "seed") for k in range(n["supp_domain"])]
    rows += [("name", f"{rng.choice(WORDS)} {rng.choice(WORDS)} {k}", "exclude list", "seed") for k in range(n["supp_name"])]
    rows += [("email", f"x{k}@supp.co.uk", "asked us to stop", "reply") for k in range(n["supp_email"])]
    rows += [("phone", f"4420{rng.randrange(10**7, 10**8)}", "dnc", "seed") for _ in range(100)]
    c.executemany("INSERT OR IGNORE INTO suppression(kind,value,reason,source) VALUES (?,?,?,?)", rows)
    # ---------------- contact_history (forms_used, whatsapp, Ray's own sales@ sync, hygiene mirrors)
    rows = []
    for k in range(n["contact_history"]):
        fid = rng.randrange(1, n["firms"] + 1)
        src = _pick(rng, (("ray_sent", 60), ("forms_used:sent", 15), ("forms_used:worked_not_sent", 10),
                          ("hygiene_mirror", 10), ("whatsapp_log:sent", 5)))
        rows.append((domains[fid - 1] if src != "whatsapp_log:sent" else None,
                     None if src == "ray_sent" else firms[fid - 1][1],
                     {"ray_sent": "email_ray", "whatsapp_log:sent": "whatsapp"}.get(src, "form"),
                     (now - timedelta(days=rng.randrange(120))).date().isoformat(), src, 1 if rng.random() < 0.03 else 0))
    c.executemany("INSERT INTO contact_history(domain,firm_name,channel,contacted_on,source,replied) VALUES (?,?,?,?,?,?)",
                  rows)
    # ---------------- events (the big one)
    data_by_type = {"send_gate": '{"ok": false, "reason": "contacted on 2026-12-01 by form (14-day form rotation)", '
                                 '"channel": "form", "kind": "rotation"}',
                    "forms_run": '{"sent": 9, "failed": 1, "dry_run": 0, "skipped_captcha": 2, "per_hour": 34.5}',
                    "form_skipped": '{"reason": "send_gate: not due"}'}
    batch = []
    for k in range(n["events"]):
        t = _pick(rng, EVENT_TYPES)
        batch.append((_ts(rng, now, 120), t, rng.randrange(1, n["firms"] + 1) if rng.random() < 0.8 else None,
                      rng.choice(("checker", "forms", "ch_bulk", "osm", "companies_house")),
                      data_by_type.get(t, '{"x": 1}')))
        if len(batch) >= 50_000:
            c.executemany("INSERT INTO events(ts,type,firm_id,source,data) VALUES (?,?,?,?,?)", batch)
            batch = []
    if batch:
        c.executemany("INSERT INTO events(ts,type,firm_id,source,data) VALUES (?,?,?,?,?)", batch)
    # ---------------- keywords
    rows = [(f"q{k} {rng.choice(TOWNS)}", _pick(rng, SEGMENTS), rng.choice(TOWNS),
             _pick(rng, (("companies_house", 3), ("brave", 2), ("ch_bulk", 3), ("osm", 1))), rng.randrange(20),
             rng.randrange(100), rng.randrange(30), rng.randrange(3), round(rng.random() * 2, 3),
             1 if rng.random() < 0.1 else 0, _ts(rng, now, 30)) for k in range(n["keywords"])]
    c.executemany("INSERT OR IGNORE INTO keywords(query,segment,area,source,runs,found,verified,positive,weight,retired,"
                  "last_run) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # ---------------- kv (attempt keys, redirects, owners, job_last)
    rows = [(f"form_try:{rng.randrange(1, n['firms'] + 1)}", (now - timedelta(days=rng.randrange(20))).date().isoformat())
            for _ in range(n["kv_try"])]
    rows += [(f"final_domain:{k}", domains[k - 1]) for k in range(1, min(n["firms"], n["kv_try"] // 2) + 1)]
    rows += [(f"job_last:{j}", now.isoformat()) for j in ("discovery", "check", "forms", "send", "placement")]
    c.executemany("INSERT OR REPLACE INTO kv(key,value) VALUES (?,?)", rows)
    # ---------------- small tables
    c.executemany("INSERT INTO spend(ts,provider,units,cost_usd,note) VALUES (?,?,?,?,?)",
                  [(_ts(rng, now, 60), rng.choice(("brave", "llm")), 1, 0.0, "x") for _ in range(n["spend"])])
    c.executemany("INSERT INTO placement_tests(mailbox,seed,token,sent_at,checked_at,result) VALUES (?,?,?,?,?,?)",
                  [("sales@constfix.co.uk", "seed@gmail.com", f"T{k}", _ts(rng, now, 60), _ts(rng, now, 60),
                    _pick(rng, (("inbox", 95), ("spam", 3), ("missing", 2)))) for k in range(n["placement"])])
    c.executemany("INSERT INTO ray_queue(kind,firm_id,title,status) VALUES (?,?,?,?)",
                  [(rng.choice(("tickbox_form", "tender", "complaint")), rng.randrange(1, n["firms"] + 1), f"item {k}",
                    rng.choice(("open", "done"))) for k in range(n["ray_queue"])])
    c.execute("COMMIT")
    # ---------------- ch_bulk (its own schema lives in finder/ch_bulk.py)
    from leadbot.finder.ch_bulk import SCHEMA as BULK
    c.executescript(BULK)
    c.execute("BEGIN")
    batch = []
    for k in range(n["ch_bulk"]):
        nm = _name(rng)
        batch.append((f"{10**7 + k}", nm, nm.lower().replace(" ltd", ""), rng.choice(("68320", "68310", "98000", "74909")),
                      _pick(rng, SEGMENTS), "E8 1AA", rng.choice(("E", "N", "SE", "RM", "GU")), rng.choice(TOWNS),
                      None, "Private Limited Company", "2020-01-01", rng.randrange(10),
                      "2026-12-01", "done" if rng.random() < 0.3 else "new"))
        if len(batch) >= 50_000:
            c.executemany("INSERT OR IGNORE INTO ch_bulk(company_no,name,name_norm,sic,segment,postcode,area,post_town,"
                          "care_of,category,incorporated,score,snapshot,state) VALUES (" + ",".join("?" * 14) + ")", batch)
            batch = []
    if batch:
        c.executemany("INSERT OR IGNORE INTO ch_bulk(company_no,name,name_norm,sic,segment,postcode,area,post_town,"
                      "care_of,category,incorporated,score,snapshot,state) VALUES (" + ",".join("?" * 14) + ")", batch)
    rows = []
    for sic in ("68320", "68310", "98000", "74909"):
        for area in ("E", "N", "SE", "RM", "GU"):
            r = rng.random()
            rows.append((f"bulk:{sic} {area}", "core", area, "ch_bulk", round(rng.random() * 2, 3) if r > 0.15 else 0.0,
                         1 if 0.15 <= r < 0.25 else 0))
    c.executemany("INSERT OR IGNORE INTO keywords(query,segment,area,source,weight,retired) VALUES (?,?,?,?,?,?)",
                  rows[:-3])                  # a few groups have no keyword row at all (weight 1 by default)
    c.execute("COMMIT")
    c.execute("PRAGMA synchronous=NORMAL")
    c.close()
    return n


# ------------------------------------------------------------------ benchmark
def _time(fn, reps: int = 3) -> float:
    out = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t) * 1000)
    return statistics.median(out)


def make_ctx(data_dir: Path):
    os.environ["LEADBOT_DATA_DIR"] = str(data_dir)
    os.environ["DRY_RUN"] = "1"
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            os.environ.pop(k, None)
    from leadbot.context import build_context
    return build_context()


def hot_paths(ctx) -> dict:
    """name -> zero-arg callable. Only read paths (or idempotent ones), so they can be repeated."""
    from leadbot.checker import gate
    from leadbot.finder import keywords
    from leadbot.forms import submit
    db = ctx.db
    sample = [r["id"] for r in db.all("SELECT id FROM firms WHERE status IN ('verified','contacted') "
                                      "ORDER BY id LIMIT 20")]
    firm_rows = [db.one("SELECT * FROM firms WHERE id=?", (i,)) for i in sample]
    paths = {
        "touches() x20 firms": lambda: [gate.touches(ctx, f) for f in firm_rows],
        "send_gate() x20 (form, first)": lambda: [gate.send_gate(ctx, f["id"], "form", "first") for f in firm_rows],
        "rotation_due(30)": lambda: submit.rotation_due(ctx, 30),
        "pick_firms(30)": lambda: submit.pick_firms(ctx, 30),
        "job_check selection": lambda: db.all(
            "SELECT id FROM firms WHERE status='found' ORDER BY CASE WHEN source='forms_used' THEN 0.9 "
            "ELSE COALESCE(score, 0) END DESC, id LIMIT 30"),
        "keywords.pick(companies_house,12)": lambda: keywords.pick(ctx, "companies_house", 12),
        "keywords.refresh_stats": lambda: keywords.refresh_stats(ctx),
        "keywords.form_yield": lambda: keywords.form_yield(ctx),
        "ch_bulk next batch": lambda: db.all(
            "SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' AND k.query='bulk:'||b.sic||' '||b.area "
            "WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 AND b.segment NOT IN ('sellers') "
            "ORDER BY b.score*COALESCE(k.weight,1) DESC, b.company_no LIMIT 40"),
        "ch_bulk next batch (proposed grouped)": lambda: bulk_next_batch(db, ["sellers"], 40),
        "ch_bulk left count": lambda: db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'"),
        "reply match: Message-ID": lambda: db.one("SELECT * FROM messages WHERE message_id_header IN (?,?) "
                                                  "ORDER BY id DESC LIMIT 1", ("<a@b>", "<c@d>")),
        "reply match: lower(contact email)": lambda: db.one(
            "SELECT m.* FROM messages m JOIN contacts c ON c.id=m.contact_id WHERE lower(c.email)=? "
            "AND m.status IN ('sent','sent_unconfirmed') ORDER BY m.sent_at DESC LIMIT 1", ("jane5@x.co.uk",)),
        "reply match: form token in body": lambda: db.one(
            "SELECT firm_id FROM messages WHERE body LIKE ? AND status IN ('sent','sent_unconfirmed') "
            "ORDER BY id DESC LIMIT 1", ("%CF0123456789%",)),
        "events: last forms_run": lambda: db.one("SELECT data FROM events WHERE type='forms_run' ORDER BY id DESC LIMIT 1"),
        "events: today by type": lambda: db.all("SELECT type, COUNT(*) FROM events WHERE ts>=datetime('now','-1 day') "
                                                "GROUP BY type"),
        "events: firm history": lambda: db.all("SELECT * FROM events WHERE firm_id=? ORDER BY id DESC LIMIT 20",
                                               (sample[0] if sample else 1,)),
        "suppressed_name x20": lambda: [__import__("leadbot.checker.rules", fromlist=["x"]).suppressed_name(db, f["name"])
                                        for f in firm_rows],
    }
    try:
        from leadbot import report
        paths["report.daily_report"] = lambda: report.daily_report(ctx, None, None, so_far=True)
        if hasattr(report, "weekly_report"):
            paths["report.weekly_report"] = lambda: report.weekly_report(ctx)
    except ImportError:
        pass
    try:
        from leadbot.hygiene import find_groups
        paths["hygiene.find_groups"] = lambda: find_groups(ctx, [])
    except ImportError:
        pass
    try:
        from leadbot.webapp import data as wd
        conn = wd.connect_ro(ctx.db.path)
        import yaml
        lim = yaml.safe_load(Path(os.environ.get("LEADBOT_LIMITS", "config/limits.yaml")).read_text()) or {}
        now = datetime.now(timezone.utc)
        paths["dashboard (all tabs)"] = lambda: wd.dashboard(conn, lim, now, True, Path(ctx.settings.data_dir))
        paths["dashboard success (current)"] = lambda: wd.success(conn, lim, now.astimezone(wd.UK), True)
        paths["dashboard success (proposed one-pass)"] = lambda: success_onepass(conn, lim, now.astimezone(wd.UK), True)
        paths["dashboard lead_quality"] = lambda: wd.lead_quality(conn, lim, now, True)
        paths["dashboard forms_tab"] = lambda: wd.forms_tab(conn, lim, now, True, Path(ctx.settings.data_dir))
    except ImportError:
        pass
    return paths


def run(scale: float = 1.0, keep: str | None = None, only: list[str] | None = None, reps: int = 3,
        reuse: str | None = None, proposed: bool = False) -> dict:
    d = Path(reuse or keep) if (reuse or keep) else Path(tempfile.mkdtemp(prefix="leadbot-scale-"))
    d.mkdir(parents=True, exist_ok=True)
    ctx = make_ctx(d)                     # opening the DB applies any new indexes/migrations (that's the 'after')
    t = time.perf_counter()
    counts = {} if reuse else generate(ctx.db.path, scale)
    gen_s = time.perf_counter() - t
    ctx.db.execute("ANALYZE")
    out = {"_generate_s": round(gen_s, 1), "_counts": counts,
           "_db_mb": round(os.path.getsize(ctx.db.path) / 1e6, 1)}
    if proposed:                       # simulate the owners applying the proposed fixes (see the report)
        from leadbot.checker import gate
        gate.touches = touches_indexed
        ctx.db.backfill_name_keys()
    for name, fn in hot_paths(ctx).items():
        if only and not any(o in name for o in only):
            continue
        try:
            out[name] = round(_time(fn, reps), 1)
        except Exception as e:
            out[name] = f"error {type(e).__name__}: {str(e)[:80]}"
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--keep", default=None)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--reuse", default=None, help="benchmark an existing generated data dir (no generation)")
    ap.add_argument("--proposed", action="store_true", help="also apply the proposed fixes for other owners' files")
    a = ap.parse_args(argv)
    res = run(a.scale, a.keep, a.only, a.reps, a.reuse, a.proposed)
    print(f"generated in {res.pop('_generate_s')} s, db {res.pop('_db_mb')} MB, rows {res.pop('_counts')}")
    for k, v in res.items():
        print(f"  {k:40} {v:>10} ms" if isinstance(v, float) else f"  {k:40} {v}")



# ------------------------------------------------------------------ per-statement profiler
class _TimedConn:
    """Wraps a sqlite3.Connection: times every execute() by SQL text (for the dashboard's raw connection)."""

    def __init__(self, conn, stats):
        self._c, self._s = conn, stats

    def execute(self, sql, params=()):
        t = time.perf_counter()
        cur = self._c.execute(sql, params)
        rows = cur.fetchall()
        self._s.setdefault(" ".join(sql.split())[:150], []).append((time.perf_counter() - t) * 1000)
        return _Rows(rows)

    def __getattr__(self, k):
        return getattr(self._c, k)


class _Rows(list):
    def fetchone(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


def profile(ctx, fn, top: int = 8) -> list[tuple[float, int, str]]:
    """Run fn() with every DB statement timed. -> [(total_ms, calls, sql)] slowest first."""
    from leadbot.db import DB
    stats: dict[str, list[float]] = {}
    orig = {k: getattr(DB, k) for k in ("execute", "one", "all", "scalar")}

    def wrap(name):
        f = orig[name]

        def g(self, sql, *a, **k):
            t = time.perf_counter()
            try:
                return f(self, sql, *a, **k)
            finally:
                stats.setdefault(" ".join(sql.split())[:150], []).append((time.perf_counter() - t) * 1000)
        return g
    for k in orig:
        setattr(DB, k, wrap(k))
    try:
        fn(stats)
    finally:
        for k, f in orig.items():
            setattr(DB, k, f)
    return sorted(((round(sum(v), 1), len(v), s) for s, v in stats.items()), reverse=True)[:top]


# ------------------------------------------------------------------ proposed touches() for leadbot/checker/gate.py
def touches_indexed(ctx, firm):
    """Drop-in replacement for checker.gate.touches(): identical result, but contact_history is read by index
    (DB.history_for: domain or shared name variant) and replies by the from_domain column, not LIKE '%@x'."""
    from leadbot.checker.gate import NOT_REAL_REPLY, WA_NOT_TOUCH, _day
    from leadbot.db import norm_domain
    from datetime import date
    db, fid = ctx.db, firm["id"]
    domains = {d for d in (firm["domain"], norm_domain(firm["website"])) if d}
    out = set()
    for m in db.all("SELECT channel, sent_at, created_at FROM messages WHERE firm_id=? AND (status='sent' OR "
                    "(channel='form' AND status IN ('failed','sending') AND sent_at IS NOT NULL))", (fid,)):
        out.add((_day(m["sent_at"] or m["created_at"]) or date.min, m["channel"]))
    replied = False
    for h in db.history_for(domains, firm["name"]):
        replied |= bool(h["replied"])
        if h["source"] == "forms_used:worked_not_sent":
            continue
        if h["source"].startswith("whatsapp_log:") and h["source"].split(":", 1)[1] in WA_NOT_TOUCH:
            continue
        out.add((_day(h["contacted_on"]) or date.min, h["channel"] or "?"))
    doms = sorted(domains)
    cats = db.all("SELECT category FROM replies WHERE firm_id=?"
                  + (f" OR from_domain IN ({','.join('?' * len(doms))})" if doms else ""), (fid, *doms))
    replied |= any(r["category"] not in NOT_REAL_REPLY for r in cats)
    return sorted(out), replied



# ------------------------------------------------------------------ proposed success() for leadbot/webapp/data.py
def success_onepass(c, limits, now, dry_run: bool) -> dict:
    """Same output as webapp.data.success(), from ONE grouped 'sent in the last 30 days' query (+ one replies query)
    instead of ~17 queries over messages+firms per refresh. The 7-day figures are filtered from the same rows."""
    from datetime import timedelta
    from leadbot.webapp.data import COLD_KINDS, NOT_REAL, POSITIVE, _pct, utc_str
    since30, since7 = utc_str(now - timedelta(days=30)), utc_str(now - timedelta(days=7))
    # one row per (firm, channel, kind-is-cold, variant, segment) with the latest send time in the window
    rows = c.execute(
        "SELECT m.firm_id, m.channel, m.variant, m.kind IN (" + ",".join("?" * len(COLD_KINDS)) + ") AS cold, "
        "MAX(m.sent_at) AS last, COALESCE(f.segment,'unknown') AS seg, f.status "
        "FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.status='sent' AND m.sent_at>=? "
        "GROUP BY m.firm_id, m.channel, m.variant, cold", (*COLD_KINDS, since30)).fetchall()
    ids = {r["firm_id"] for r in rows if r["cold"]}
    reply_rows = []
    if ids:
        q = ",".join(str(int(i)) for i in ids)
        reply_rows = c.execute(f"SELECT firm_id, category, received_at FROM replies WHERE firm_id IN ({q}) "
                               f"AND received_at>=?", (since30,)).fetchall()

    def funnel(firms: set, since: str) -> dict:
        if not firms:
            return {"contacted": 0, "replied": 0, "positive": 0, "approved": 0,
                    "reply_rate": 0.0, "positive_rate": 0.0, "approved_rate": 0.0}
        cats: dict = {}
        for r in reply_rows:
            if r["firm_id"] in firms and (r["received_at"] or "") >= since:
                cats.setdefault(r["firm_id"], set()).add(r["category"] or "other")
        replied = sum(1 for s in cats.values() if s - set(NOT_REAL))
        positive = sum(1 for s in cats.values() if s & set(POSITIVE))
        appr = len(firms & approved)
        n = len(firms)
        return {"contacted": n, "replied": replied, "positive": positive, "approved": appr,
                "reply_rate": _pct(replied, n), "positive_rate": _pct(positive, n), "approved_rate": _pct(appr, n)}

    approved = {r["firm_id"] for r in rows if r["status"] == "approved"}
    out = {}
    for label, since in (("7d", since7), ("30d", since30)):
        win = [r for r in rows if (r["last"] or "") >= since]
        cold = [r for r in win if r["cold"]]
        segs = list(dict.fromkeys(r["seg"] for r in win))
        out[label] = {
            "channels": {ch: funnel({r["firm_id"] for r in cold if r["channel"] == ch}, since) for ch in ("form", "email")},
            "segments": sorted(({"segment": s, **funnel({r["firm_id"] for r in cold if r["seg"] == s}, since)}
                                for s in segs), key=lambda x: -x["contacted"]),
        }
    sent_n: dict = {}
    for r in rows:
        if r["channel"] == "email" and r["variant"] is not None:
            sent_n.setdefault(r["variant"], set()).add(r["firm_id"])
    ab = []
    for v in sorted(sent_n):
        f = funnel({r["firm_id"] for r in rows if r["cold"] and r["channel"] == "email" and r["variant"] == v}, since30)
        ab.append({"variant": v, "sent": len(sent_n[v]), "reply_rate": f["reply_rate"],
                   "positive_rate": f["positive_rate"]})
    out["subjects"] = ab
    return out


# ------------------------------------------------------------------ proposed bulk batch for leadbot/finder/ch_bulk.py
def bulk_next_batch(db, off_segments: list[str], limit: int) -> list:
    """Same rows, same order as ch_bulk.discover()'s
        SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' AND k.query='bulk:'||b.sic||' '||b.area
        WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 AND b.segment NOT IN (...)
        ORDER BY b.score*COALESCE(k.weight,1) DESC, b.company_no LIMIT ?
    but without sorting every waiting row: the best `limit` rows of each (sic, area) group come off the
    ch_bulk_pick index (state, sic, area, score), then the groups are merged by score x weight."""
    off = list(off_segments) or ["-"]
    weights = {r["query"]: (r["weight"], r["retired"]) for r in
               db.all("SELECT query, weight, retired FROM keywords WHERE source='ch_bulk'")}
    groups = db.all("SELECT sic, area, MAX(score) AS top FROM ch_bulk WHERE state='new' GROUP BY sic, area")
    cand = []
    q = ",".join("?" * len(off))
    best = sorted(((g["top"] or 0) * w, g["sic"], g["area"], w) for g in groups
                  for w, ret in [weights.get(f"bulk:{g['sic']} {g['area']}", (1, 0))] if not ret and (w or 0) > 0)
    for bound, sic, area, w in reversed(best):
        if len(cand) >= limit and bound < cand[limit - 1][0]:
            break                          # no row of this or any later group can make the top `limit`
        rows = db.all(f"SELECT * FROM ch_bulk WHERE state='new' AND sic IS ? AND area IS ? AND segment NOT IN ({q}) "
                      "ORDER BY score DESC, company_no LIMIT ?", (sic, area, *off, limit))
        cand += [((r["score"] or 0) * w, r) for r in rows]
        cand.sort(key=lambda x: (-x[0], x[1]["company_no"]))
        del cand[limit:]
    return [r for _, r in cand]


if __name__ == "__main__":
    sys.exit(main())
