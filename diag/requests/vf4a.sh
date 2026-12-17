uptime
ps
logs voice-agent --since 1h --tail 120
logs asterisk --since 1h --tail 80
sql: SELECT key, value FROM kv WHERE key LIKE 'voice%' ORDER BY key
sql: SELECT ts, type, substr(data,1,250) FROM events WHERE type LIKE 'voice%' ORDER BY id DESC LIMIT 10
