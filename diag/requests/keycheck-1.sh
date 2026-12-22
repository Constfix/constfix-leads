sql: SELECT ts, substr(data,1,200) FROM events WHERE type='voice_keys_saved' ORDER BY id DESC LIMIT 4
sql: SELECT datetime('now') AS now_utc, (SELECT MAX(ts) FROM spend WHERE provider='llm') AS last_paid_ai_answer, (SELECT COUNT(*) FROM spend WHERE provider='llm' AND ts > datetime('now','-60 minutes')) AS ai_answers_last_hour, (SELECT COUNT(*) FROM spend WHERE provider='llm' AND ts > '2026-12-22 11:44:00') AS since_new_key
sql: SELECT ts, type, substr(data,1,260) FROM events WHERE (data LIKE '%anthropic 4%' OR data LIKE '%credit balance%' OR data LIKE '%billing%' OR type LIKE '%llm_error%') ORDER BY id DESC LIMIT 12
sql: SELECT date(ts) d, COUNT(*) n, ROUND(SUM(cost_usd),2) usd FROM spend WHERE provider='llm' AND ts > date('now','-6 days') GROUP BY d ORDER BY d
