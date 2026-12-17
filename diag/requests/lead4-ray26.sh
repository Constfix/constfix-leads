sql: SELECT id, started_at, ended_at, state, outcome, answered_by FROM voice_calls WHERE id=26
sql: SELECT j.key AS n, json_extract(j.value,'$.who') AS who, json_extract(j.value,'$.text') AS text, substr(json_extract(j.value,'$.note'),1,120) AS note FROM voice_calls v, json_each(v.transcript) j WHERE v.id=26
sql: SELECT metrics FROM voice_calls WHERE id=26
sql: SELECT ts, type, substr(data,1,400) FROM events WHERE ts >= '2026-12-17 23:45' AND ts < '2026-12-17 23:52' AND type LIKE 'voice%' ORDER BY id LIMIT 80
leadbot voice.quality --report --n 1
sql: SELECT notes FROM voice_brain_coach WHERE src='live' AND call_id=26
