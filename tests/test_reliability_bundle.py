"""Reliability bundle (BUG QUEUE, 16 Dec): job_failed events say what broke and where; every module is pre-imported
before the lane threads start (the 15 Dec KeyError / ImportError import race); reasons never say the same phrase
twice (Ray: "the site's server refused it (Contact Form 7, HTTP 404) the site's server refused it (...)")."""
import json
import pkgutil
from datetime import timedelta

import leadbot
import leadbot.main as M
from leadbot.forms import prefilter
from leadbot.proof_words import dedupe_reason, join_reasons

REFUSED = "the site's server refused it (Contact Form 7, HTTP 404)"


# ------------------------------------------------------------------ 1. job_failed: message + where, no secrets
def test_job_failed_records_message_and_our_code_line(ctx):
    def boom(c):
        from leadbot.forms import answers
        answers.office_for({"form_address": 5})          # AttributeError inside leadbot/forms/answers.py

    M.Job("forms", boom, every=timedelta(minutes=1)).run(ctx)
    d = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='job_failed' ORDER BY id DESC LIMIT 1"))
    assert d["job"] == "forms" and d["error"] == "AttributeError" and "get" in d["message"]
    assert d["where"].startswith("forms/answers.py:") and "office_for" in d["where"] and "get(" in d["line"]


def test_job_failed_message_never_holds_secrets(ctx):
    def leak(c):
        raise KeyError("token=1234567890:AAEhBOweik9ai2o4oeFakeTokenValue123456 password=hunter2")

    M.Job("check", leak, every=timedelta(minutes=1)).run(ctx)
    d = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='job_failed' ORDER BY id DESC LIMIT 1"))
    assert d["error"] == "KeyError" and "hunter2" not in d["message"] and "AAEhBO" not in d["message"]
    assert M.redact("Bearer abc.def api_key: XYZ") == "Bearer=… api_key=…"


# ------------------------------------------------------------------ 1. the import race: every module pre-imported
def test_every_module_is_preimported_before_threads():
    on_disk = {m.name.split(".", 1)[1] for m in pkgutil.walk_packages(leadbot.__path__, "leadbot.")
               if not m.name.endswith("__main__")}
    assert on_disk <= set(M.PREIMPORT), sorted(on_disk - set(M.PREIMPORT))[:10]
    assert {"forms.widgets", "forms.reword", "forms.unblock", "checker.gate", "tools.failure_report"} <= set(M.PREIMPORT)
    assert not any(x.endswith("__main__") for x in M.PREIMPORT)
    M._preimport()                                       # never raises


# ------------------------------------------------------------------ 2. a reason says each phrase once
def test_reason_phrases_once():
    assert join_reasons(REFUSED, "", REFUSED) == REFUSED
    assert join_reasons("refused (HTTP 403)", "LiteSpeed 403: server rule") == "refused (HTTP 403); LiteSpeed 403: server rule"
    assert dedupe_reason(f"{REFUSED} {REFUSED}") == REFUSED
    assert dedupe_reason("a; b; a") == "a; b" and dedupe_reason("their form x") == "their form x"


def test_prefilter_sweep_reason_is_not_doubled(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
                        "VALUES ('Dup Ltd','dup.test','https://dup.test','test','verified','form',1,'https://dup.test/c',1)")
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, proof_net, created_at) "
                   "VALUES (?,?,?,?,?,?,?,datetime('now'))", (fid, "form", "first", "x", "failed", REFUSED, REFUSED))
    assert prefilter.sweep_failures(ctx, 72)["notfound"] == 1
    why = json.loads(ctx.db.kv_get(f"{prefilter.FILTER}{fid}"))["why"]
    assert why == REFUSED, why
    assert prefilter.gate_block(ctx, fid).count("refused it") == 1
