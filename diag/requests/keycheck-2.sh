sql: SELECT datetime('now') AS now_utc, (SELECT COUNT(*) FROM spend WHERE provider='llm' AND ts > '2026-12-22 11:45:20') AS ai_answers_since_key, (SELECT COUNT(*) FROM events WHERE ts > '2026-12-22 11:45:20' AND data LIKE '%anthropic 4%') AS refusals_since_key, (SELECT MAX(ts) FROM events) AS last_event
sql: SELECT ts, type, substr(data,1,220) FROM events WHERE ts > '2026-12-22 11:41:00' AND (type LIKE '%llm%' OR type LIKE '%error%' OR data LIKE '%anthropic%') ORDER BY id DESC LIMIT 14
sql: SELECT type, COUNT(*) n, MAX(ts) last FROM events WHERE ts > '2026-12-22 11:41:00' GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT type, COUNT(*) n, MIN(ts) first, MAX(ts) last FROM events WHERE ts > '2026-12-19' AND (type LIKE '%solver%' OR type LIKE '%competitor%' OR type LIKE '%free%' OR type LIKE '%captcha%') GROUP BY type ORDER BY n DESC LIMIT 25
sql: SELECT id, created_at, status, outcome, test FROM voice_calls ORDER BY id DESC LIMIT 5
logs leadbot --since 12m --tail 40
