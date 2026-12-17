sql: SELECT j.key, j.value FROM voice_calls v, json_each(v.metrics, '$.hearing_segments') j WHERE v.id=26
sql: SELECT ts, type, substr(data,1,280) FROM events WHERE ts >= '2026-12-17 23:45:30' AND ts < '2026-12-17 23:47:30' AND type NOT LIKE 'voice_test_latency' AND type NOT IN ('voice_error') ORDER BY id LIMIT 60
