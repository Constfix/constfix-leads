"""Agent 14: the two hook patches for files other agents own (docs/patches/*.patch).

They must apply cleanly to this tree; the forms lane's cap must stop counting assisted sends; and the patched send_gate must clear a CAPTCHA form ONLY with assist=True,
while every other rule still blocks (suppression, PECR, the 30-day rule). Checked on a patched copy of the package in
a temporary folder, in a separate Python process, so this tree is never changed."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
# forms_cap_assist.patch is built in since INV1's accepted-forms cap (16 Dec): submit._OWN leaves 'assist' and 'by_hand'
# rows out of every daily count (test below), so the old patch no longer applies either way.
# gate_assist.patch and check_assist.patch are built in too (send_gate(..., assist=False) and the checker's 'assist'
# channel, tests below); the email lane (16 Dec) moved the lines around them, so the old patches no longer apply either
# way. The behaviour test further down runs on a copy of this tree as it is.
PATCHES: list = []


def test_send_gate_assist_is_built_in():
    import inspect
    from leadbot.checker import gate as G
    sig = inspect.signature(G.send_gate)
    assert "assist" in sig.parameters and sig.parameters["assist"].default is False
    assert "assist" in inspect.signature(G._gate).parameters


def test_checker_assist_channel_is_built_in():
    import inspect
    from leadbot.checker import check as C
    src = inspect.getsource(C)
    assert "elif form_url and _assist_wanted(ctx, notes):" in src and hasattr(C, "_assist_wanted")


def test_forms_cap_leaves_assist_and_by_hand_out():
    from leadbot.forms import submit as S
    assert "'assist'" in S._OWN and "'by_hand'" in S._OWN
    assert S._OWN in S._ATTEMPT and S._OWN in S._ACCEPTED


def test_patches_apply_or_are_already_in():
    for p in PATCHES:
        assert p.exists(), p
        fwd = subprocess.run(["git", "apply", "--check", str(p)], cwd=ROOT, capture_output=True, text=True)
        rev = subprocess.run(["git", "apply", "--check", "--reverse", str(p)], cwd=ROOT, capture_output=True, text=True)
        assert fwd.returncode == 0 or rev.returncode == 0, (p.name, fwd.stderr, rev.stderr)


SCRIPT = textwrap.dedent("""
    import json, sys
    from datetime import datetime
    from leadbot.context import UK, build_context
    from leadbot.checker import gate as G
    from leadbot.checker import check as C
    from leadbot.assist import core
    ctx = build_context()
    ctx.now = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=UK)
    notes = {"has_form": True, "captcha": True, "usable": False, "captcha_signals": ["field:What is 3 + 4?"]}
    def firm(name, **kw):
        row = {"name": name + " Ltd", "domain": name + ".test", "website": "https://" + name + ".test/", "source": "t",
               "status": "verified", "channel": "form", "is_corporate": 1, "form_url": "https://" + name + ".test/contact",
               "form_notes": json.dumps(notes), "fact_text": "looks after blocks", "fact_quote": "We manage 40 blocks",
               "fact_url": "https://" + name + ".test/about", "score": 1}
        row.update(kw)
        return ctx.db.insert(f"INSERT INTO firms({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    out = {}
    a = firm("alpha")
    out["plain"] = G.send_gate(ctx, a, "form", "first")
    out["assist"] = G.send_gate(ctx, a, "form", "first", assist=True)
    out["assist_email"] = G.send_gate(ctx, a, "email", "first", assist=True)
    b = firm("beta", channel="assist")
    out["assist_channel"] = G.send_gate(ctx, b, "form", "first", assist=True)
    ctx.db.suppress("domain", "beta.test", "test", "test")
    out["suppressed"] = G.send_gate(ctx, b, "form", "first", assist=True)
    c = firm("gamma", is_corporate=0)
    out["sole_trader"] = G.send_gate(ctx, c, "form", "first", assist=True)
    d = firm("delta", form_notes=json.dumps({**notes, "no_solicitation": True}))
    out["no_sales"] = G.send_gate(ctx, d, "form", "first", assist=True)
    e = firm("eps")
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (e, "email", "first", "x", "sent", "2026-12-01 10:00:00"))
    out["thirty_days"] = G.send_gate(ctx, e, "form", "first", assist=True)
    ctx.db.kv_set("forms_paused", "1")
    out["forms_paused"] = G.send_gate(ctx, a, "form", "first", assist=True)
    ctx.db.kv_set("forms_paused", "0")
    out["hooks"] = [core.gate_hooked(), core.checker_hooked()]
    core.set_on(ctx, True)
    out["queue"] = [i["name"] for i in core.candidates(ctx)]
    out["wanted"] = C._assist_wanted(ctx, notes)
    core.set_on(ctx, False)
    out["wanted_off"] = C._assist_wanted(ctx, notes)
    # separate caps: an assisted send counts for assist only, not toward the forms lane's 250
    from leadbot.forms.submit import done_today as lane_done
    ctx.settings.dry_run = False
    for v in ("assist", None):
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, variant) VALUES (?,?,?,?,?,?,?)",
                      (a, "form", "first", "x", "sent", "2026-12-15 09:30:00", v))
    out["caps"] = [lane_done(ctx), core.done_today(ctx)]
    print("RESULT " + json.dumps(out))
""")


def test_patched_gate_allows_only_the_captcha(tmp_path):
    tree = tmp_path / "tree"
    shutil.copytree(ROOT / "leadbot", tree / "leadbot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", tree / "config")
    lim = tree / "config" / "limits.yaml"        # this test is about the queue switched ON (Ray: off live, 16 Dec 04:57)
    lim.write_text(lim.read_text().replace("  captcha_queue: false", "  captcha_queue: true", 1))
    shutil.copytree(ROOT / "data" / "seed", tree / "data" / "seed")
    for p in PATCHES:
        rev = subprocess.run(["git", "apply", "--check", "--reverse", str(p)], cwd=tree, capture_output=True)
        if rev.returncode != 0:                      # not in this tree yet: apply it to the copy
            r = subprocess.run(["git", "apply", str(p)], cwd=tree, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_",
                                                                     "LEADBOT_"))}
    env.update({"LEADBOT_DATA_DIR": str(tmp_path / "run"), "DRY_RUN": "1", "PYTHONPATH": str(tree)})
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=tree, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    line = next(x for x in r.stdout.splitlines() if x.startswith("RESULT "))
    out = json.loads(line[7:])
    assert out["plain"][0] is False and "CAPTCHA" in out["plain"][1]          # the forms lane: still no CAPTCHAs
    assert out["assist"][0] is True                                             # Ray solves it: allowed
    assert out["assist_email"][0] is False
    assert out["assist_channel"][0] is True
    assert out["suppressed"][0] is False and "suppressed" in out["suppressed"][1]
    assert out["sole_trader"][0] is False and "PECR" in out["sole_trader"][1]
    assert out["no_sales"][0] is False
    assert out["thirty_days"][0] is False and "30-day" in out["thirty_days"][1]
    assert out["forms_paused"][0] is False
    assert out["hooks"] == [True, True]
    assert out["queue"] == ["alpha Ltd"]                     # beta suppressed, gamma sole trader, delta 'no sales', eps 30 days
    assert out["wanted"] is True and out["wanted_off"] is False
    assert out["caps"] == [1, 1]                             # lane: its own send only; assist: its own only
