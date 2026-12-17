sql: SELECT id, state, outcome, started_at, ended_at, duration_s, substr(metrics,1,300) FROM voice_calls ORDER BY id DESC LIMIT 3
sql: SELECT ts, type, substr(data,1,300) FROM events WHERE type LIKE 'voice%' ORDER BY id DESC LIMIT 6
sipreg
asterisklog
logs voice-agent --since 10m --tail 80
