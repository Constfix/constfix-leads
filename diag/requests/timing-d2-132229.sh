sql: SELECT id, ts, type, substr(data,1,300) FROM events WHERE ts BETWEEN '2026-12-17 13:02:30' AND '2026-12-17 13:04:20' ORDER BY id
sql: SELECT id, ts, provider, units, substr(note,1,80) FROM spend WHERE ts BETWEEN '2026-12-17 13:02:30' AND '2026-12-17 13:04:20' ORDER BY id
sql: SELECT id, started_at, ended_at, duration_s, state, outcome FROM voice_calls WHERE id>=7 ORDER BY id
