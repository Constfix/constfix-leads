"""SARAH-TIMING 18 Dec (robot calls #343 on, Sarah on Opus 5.5 at low effort): the robot report kept only each
call's median time to first words, so 'is Opus fast enough?' could not be answered per request. Now each call keeps
the model's per-request first-words times, replies it thought before, replies cut at max_tokens and turns the backup
answered, and the summary shows them over all calls. Fake data only."""
import json

from leadbot.voice import loopback as lb
from leadbot.voice import loopback_score as ls


def test_a_calls_score_keeps_the_models_per_request_numbers():
    m = {"llm_ttft_ms": [1900, 2100, 1700], "llm_thinking": 3, "llm_cut_max_tokens": 1, "llm_backup_turns": 2}
    n = ls.score({"events": []}, {"metrics": m, "transcript": []})["n"]
    assert n["sarah_llm_ttft_ms"] == [1900, 2100, 1700] and n["sarah_llm_cut_max_tokens"] == 1
    assert n["sarah_llm_backup_turns"] == 2 and n["sarah_llm_thinking"] == 3
    assert {"llm_ttft_ms", "llm_cut_max_tokens", "llm_backup_turns", "llm_thinking"} <= set(lb.STAGE_KEYS)


def test_the_summary_shows_the_models_speed_over_every_request(ctx):
    rdb = lb.robot_db(ctx)
    for tt, cut in (([600, 700, 650], 0), ([1900, 2100, 2400, 1800], 1)):
        n = {"sarah_llm_ttft_ms": tt, "sarah_llm_cut_max_tokens": cut, "sarah_llm_backup_turns": cut,
             "sarah_llm_thinking": len(tt) if cut else 0}
        rdb.execute("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, state, scores, fails) VALUES "
                    "(datetime('now'), '2026-12-18', 'local', 'game', 'piper', 'done', ?, 0)",
                    (json.dumps({"n": n, "fails": []}),))
    s = lb.summary(ctx, since_id=1)
    assert s["llm_ttft_n"] == 7 and s["llm_ttft_ms_median"] == 1800 and s["llm_ttft_ms_p90"] == 2400
    assert s["llm_cut_max_tokens"] == 1 and s["llm_backup_turns"] == 1 and s["llm_thinking"] == 4
    assert "model: first words median 1800 ms, p90 2400 ms over 7 requests" in lb.summary_text(ctx, since_id=1)
