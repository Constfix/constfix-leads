status
leadbot voice.brain --report
leadbot voice.loopback --report --summary --since-id 441
sql: SELECT COUNT(*) AS calls, SUM(COALESCE(json_extract(metrics,'$.stall_resumes'),0)) AS stall_resumes, SUM(COALESCE(json_extract(metrics,'$.echo_barge_ins'),0)) AS barges, ROUND(AVG(json_extract(metrics,'$.gap_answer_audio_ms_median'))) AS gap_ms FROM voice_calls WHERE started_at >= '2026-12-18 00:40'
