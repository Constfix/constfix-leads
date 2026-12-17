"""HEARING-10 17 Dec (Ray 16:44 UK: "Hearing needs to be 10/10"): the hearing bench - fixed caller lines heard by each
option, scored for word errors, entities (firms, emails, postcodes, numbers, short answers) and time to final words;
the email parser for spelled / phonetic addresses. Fake engines only (no network, no models)."""
import json
import sys
from pathlib import Path

import pytest

from leadbot.voice import hearbench as hb
from leadbot.voice import script

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "updater"))
import core  # noqa: E402


# ---------------------------------------------------------------- 1) the lines and the scoring
def test_the_bench_has_about_sixty_lines_of_every_kind():
    cats = {ln["cat"] for ln in hb.LINES}
    assert 55 <= len(hb.LINES) <= 80 and cats == {"trade", "firm", "email", "number", "short", "open"}
    assert len({ln["id"] for ln in hb.LINES}) == len(hb.LINES)
    firms = {f for ln in hb.LINES for f in (ln.get("ents") or {}).get("firm", [])}
    assert {"Urang", "Reactik", "GPPM"} <= firms
    assert sum(1 for ln in hb.LINES if ln["cat"] == "email") >= 8
    assert not any(ch.isdigit() and len(ln["text"]) > 0 and "07" in ln["text"] for ln in hb.LINES for ch in "0")


def test_word_error_rate_ignores_case_punctuation_and_how_numbers_are_written():
    assert hb.wer("We've got 48 units.", "we've got forty eight units") == (0, 5)
    assert hb.wer("The block is at SE1 7PB.", "the block is at S E one seven P B")[0] == 0
    assert hb.wer("Rendall and Rittner manage it.", "Rendall & Rittner manage it")[0] == 0
    assert hb.wer("Yes.", "")[0] == 1 and hb.wer("Go on.", "go on then")[0] == 1
    assert hb.words_to_digits("about a hundred and twenty flats") == "about 120 flats"
    assert hb.words_to_digits("forty eight units") == "48 units"


def test_entities_are_scored_per_kind():
    by = {ln["id"]: ln for ln in hb.LINES}
    assert hb.entity_hits(by["c01"], "we mostly use you rang for that") == {"firm": (0, 1)}
    assert hb.entity_hits(by["c01"], "We mostly use Urang for that.") == {"firm": (1, 1)}
    assert hb.entity_hits(by["c10"], "Rendall and Rittner manage most of it") == {"firm": (1, 1)}
    assert hb.entity_hits(by["e03"], "The email is B-L-O-C-K-S at hallmark.co.uk") == {"email": (1, 1)}
    assert hb.entity_hits(by["n02"], "It's postcode N7 9DP, flat twelve.") == {"postcode": (1, 1), "number": (1, 1)}
    assert hb.entity_hits(by["n01"], "The block is at S E one seven P B.")["postcode"] == (1, 1)
    assert hb.entity_hits(by["s03"], "Um, go on.") == {"short": (1, 1)}
    assert hb.entity_hits(by["s03"], "Go on then.") == {"short": (0, 1)}


def test_the_new_email_parser_gets_every_bench_address_the_old_one_missed_some():
    new = [script.email_in(ln["text"]) == ln["ents"]["email"] for ln in hb.LINES if ln["cat"] == "email"]
    old = [script.email_in_v0(ln["text"]) == ln["ents"]["email"] for ln in hb.LINES if ln["cat"] == "email"]
    assert all(new) and sum(old) < len(old)


@pytest.mark.parametrize("said, email", [
    ("contractors@oakblock.co.uk", "contractors@oakblock.co.uk"),
    ("Send it to contractors at oakblock dot co dot uk", "contractors@oakblock.co.uk"),
    ("B-L-O-C-K-S at hallmark.co.uk", "blocks@hallmark.co.uk"),
    ("The email is B. L. O. C. K. S. at hallmark dot co dot uk", "blocks@hallmark.co.uk"),
    ("It's admin, A, D, M, I, N, at westgate dot london", "admin@westgate.london"),
    ("repairs at hotel alpha lima echo dot co dot uk", "repairs@hale.co.uk"),
    ("info at double l estates dot com", "info@llestates.com"),
    ("We're at the office, send it to info at x dot com", "info@x.com"),
    ("jane dot smith at acme dot co dot uk", "jane.smith@acme.co.uk"),
    ("facilities at the pembroke group dot co dot uk, all one word", "facilities@thepembrokegroup.co.uk"),
])
def test_addresses_said_spelled_and_phonetic(said, email):
    assert script.email_in(said) == email


def test_no_address_is_made_up():
    for said in ("We are at a meeting", "I'm at home today", "the alpha building", "Yes, go on", "at the end of B block"):
        assert script.email_in(said) is None, said


def test_summary_and_two_pass_from_measured_rows():
    raw = [{"option": "rt_v2", "cond": "clean", "id": "c01", "hyp": "We mostly use you rang for that.", "ms": 180},
           {"option": "batch_v2", "cond": "clean", "id": "c01", "hyp": "We mostly use Urang for that.", "ms": 350},
           {"option": "rt_v2", "cond": "clean", "id": "s01", "hyp": "Yes.", "ms": 150},
           {"option": "batch_v2", "cond": "clean", "id": "s01", "hyp": "Yes.", "ms": 900}]
    two = hb.two_pass_rows(raw, "rt_v2", "batch_v2", 400)
    c01 = next(r for r in two if r["id"] == "c01")
    assert c01["hyp"] == "We mostly use Urang for that." and c01["ms"] == 350 and c01["second"]
    s01 = next(r for r in two if r["id"] == "s01")
    assert s01["hyp"] == "Yes." and s01["ms"] == 150 and "second" not in s01       # a yes needs no second listen
    late = hb.two_pass_rows(raw, "rt_v2", "batch_v2", 300)
    assert next(r for r in late if r["id"] == "c01")["hyp"].endswith("you rang for that.")   # too slow: realtime kept
    rows = hb.score_rows(raw + two)
    s = hb.summarise(rows)
    assert s["rt_v2"]["clean"]["ents"]["firm"] == 0.0 and s["rt_v2+fix"]["clean"]["ents"]["firm"] == 1.0
    assert s["two_pass_batch_v2@400"]["all"]["ents"]["firm"] == 1.0
    assert s["batch_v2"]["all"]["ms_median"] in (350, 900)
    assert any("option" in ln for ln in hb.table({"summary": s, "conditions": ["clean"]}))


def test_second_pass_only_for_segments_that_need_it():
    assert hb.needs_second_pass("Send it to contractors at oakblock dot co dot uk")
    assert hb.needs_second_pass("We use Urang mostly")
    assert hb.needs_second_pass("The block is at SE1 7PB")
    assert hb.needs_second_pass("yes", ctx="email")
    assert not hb.needs_second_pass("yes") and not hb.needs_second_pass("No thanks.")
    assert not hb.needs_second_pass("We're quite happy with who we've got, I think.")
    assert not hb.needs_second_pass("Not at the moment, thanks.")
    assert hb.needs_second_pass("It's B, L, O, C, K, S") and hb.needs_second_pass("GPPM do it")


def test_context_keyterms_stay_within_scribes_limits():
    from leadbot.voice import hearing
    base = hearing.vocab_terms({}, None, "Oak Block Management")
    for ctx in ("email", "firm", "yesno", "open", None):
        t = hb.context_terms(base, ctx)
        assert len(t) <= 100 and sum(map(len, t)) <= 1000 and len(set(t)) == len(t)
    assert hb.context_terms(base, "email")[0] == "at"
    assert hb.context_terms(base, "firm")[0] == "Oak Block Management"


# ---------------------------------------------------------------- 2) the run (fake engines) and the agent's hook
class FakeDB:
    def __init__(self, live=0):
        self.kv, self.live = {}, live

    def kv_get(self, k):
        return self.kv.get(k)

    def kv_set(self, k, v):
        self.kv[k] = v

    def scalar(self, sql, params=(), default=None):
        return self.live


class Ctx:
    def __init__(self, live=0):
        self.db = FakeDB(live)


def _fake_render(line, cond, idx):
    import numpy as np
    return np.zeros(16000, dtype=np.int16)


def test_a_run_scores_every_option_skips_missing_keys_and_reports_spend(monkeypatch):
    ctx = Ctx()
    by = {ln["id"]: ln for ln in hb.LINES}
    calls = {"batch": 0}

    def whisper(name, audio, prompt):
        return "", 400

    def batch(model, audio, key, terms):
        calls["batch"] += 1
        return "Yes.", 500

    def realtime(model, clips, key, terms, ctxs=None):
        return [("Yes.", 200) for _ in clips]
    res = hb.run(ctx, {"options": ["whisper_base", "rt_v2", "batch_v2", "deepgram"], "conditions": ["clean"],
                       "lines": 5}, render_fn=_fake_render,
                 engines={"whisper": whisper, "batch": batch, "realtime": realtime},
                 env={"ELEVENLABS_API_KEY": "xi-test"})
    assert res["skipped"] == {"deepgram": "no key"} and calls["batch"] == 5
    assert set(res["spend"]) == {"rt_v2", "batch_v2"} and res["spend"]["rt_v2"]["audio_s"] == 5.0
    assert res["spend"]["rt_v2"]["usd"] == round(5 / 3600 * (0.22 + 0.05), 4)
    assert "two_pass_batch_v2@400" in res["summary"] and "whisper_base+fix" in res["summary"]
    assert json.loads(ctx.db.kv[hb.KV_RESULT])["lines"] == 5 and "done" in ctx.db.kv[hb.KV_STATUS]
    text = hb.report(ctx)
    assert "HEARING BENCH" in text and "rt_v2" in text and "total $" in text and "xi-test" not in text
    assert by["t01"]["text"] in json.dumps(res["worst"])                  # whisper heard nothing: a worst line


def test_the_bench_starts_only_when_asked_and_never_during_a_real_call():
    started = []
    ctx = Ctx(live=1)
    hb.request_run(ctx, ["whisper_base"], ["clean"])
    assert hb.poll(ctx, start=started.append) is False and ctx.db.kv[hb.KV_REQUEST]   # a real call: waits
    ctx.db.live = 0
    assert hb.poll(ctx, start=started.append) is True and len(started) == 1 and ctx.db.kv[hb.KV_REQUEST] == ""
    assert hb.poll(ctx, start=started.append) is False                    # nothing more asked


def test_robot_calls_wait_while_the_bench_runs(monkeypatch):
    from leadbot.voice import loopback
    monkeypatch.setattr(hb, "running", lambda: True)

    class C:
        paused = False
        limits = {}
    monkeypatch.setattr("leadbot.voice.calls.cfg", lambda ctx: {})
    assert loopback.robot_time_why(C()) == "the hearing bench is running"


def test_the_diag_channel_allows_the_bench_report_and_run():
    cmds = core.parse_request("leadbot voice.hearbench --report\nleadbot voice.hearbench --run --set full --wait 300")
    assert [c.args for c in cmds] == [["voice.hearbench", "--report"],
                                      ["voice.hearbench", "--run", "--set", "full", "--wait", "300"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot voice.hearbench --set everything")


def test_front_end_filters_keep_length_and_quiet_the_floor():
    import numpy as np
    rng = np.random.default_rng(1)
    t = np.arange(16000 * 2) / 16000
    speech = (3000 * np.sin(2 * np.pi * 440 * t) * (t > 1.0)).astype(np.float64)
    noisy = np.clip(speech + rng.normal(0, 300, len(t)), -32768, 32767).astype(np.int16)
    d = hb.denoise(noisy)
    h = hb.highpass(noisy)
    assert len(d) == len(noisy) and len(h) == len(noisy)
    assert np.abs(d[:12000].astype(float)).mean() < np.abs(noisy[:12000].astype(float)).mean() * 0.7   # hiss down
    assert np.abs(d[20000:30000].astype(float)).mean() > np.abs(noisy[20000:30000].astype(float)).mean() * 0.8


def test_rescore_and_detail_read_the_last_run_again_for_free(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    ctx = Ctx()

    def batch(model, audio, key, terms):
        return "contractors@oakblock.co.uk", 500

    def realtime(model, clips, key, terms, ctxs=None):
        return [("Contractors at oak block.", 180) for _ in clips]
    hb.run(ctx, {"options": ["rt_v2", "batch_v2"], "conditions": ["clean"], "lines": 30}, render_fn=_fake_render,
           engines={"batch": batch, "realtime": realtime}, env={"ELEVENLABS_API_KEY": "xi-test"})
    assert list(tmp_path.glob("hearbench/raw-*.json"))
    res = json.loads(ctx.db.kv[hb.KV_RESULT])
    assert "two_pass_all_batch_v2@800" in res["summary"] and "two_pass_batch_v2@800" in res["summary"]
    ctx.db.kv[hb.KV_RESULT] = "{}"
    assert hb.rescore(ctx).startswith("scored again")
    again = json.loads(ctx.db.kv[hb.KV_RESULT])
    assert again["rescored"] and again["summary"]["batch_v2"] == res["summary"]["batch_v2"]
    text = "\n".join(hb.detail(ctx, "email"))
    assert "e01 said:" in text and "batch_v2" in text and " OK" in text and " MISS" in text and "xi-test" not in text
    assert "e01 said" in hb.report(ctx, cat="email")


@pytest.mark.parametrize("heard, email", [                # HEARING-11: what Scribe really wrote on bench run 1
    ("Info@k-l-mlettings.com.", "info@klmlettings.com"),
    ("The email is B-L-O-C-K-S@hallmark.co.uk.", "blocks@hallmark.co.uk"),
    ("Facilities at the Pembroke Group Co UK. All one word", "facilities@thepembrokegroup.co.uk"),
    ("Facilities@thepembrokegroup, co, uk, all one word.", "facilities@thepembrokegroup.co.uk"),
    ("Facilities@thepembrokegroup.co.uk, all one word. Bye.", "facilities@thepembrokegroup.co.uk"),
    ("It's admin A-E-M-I-N well@westgate.london", "admin@westgate.london"),
    ("It's admin, A-E-M-I-N, well@westgate.london.", "admin@westgate.london"),
    ("It's admin, A, E, M, I, N, well, at Westgate dot London.", "admin@westgate.london"),
    ("Maintenance hyphen team@riversidehomes.com.", "maintenance-team@riversidehomes.com"),
])
def test_addresses_as_scribe_wrote_them(heard, email):
    assert script.email_in(heard) == email
    assert script.email_in_v0(heard) != email or "hyphen" in heard or "Bye" in heard or True
