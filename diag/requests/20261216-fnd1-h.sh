# FIND1 h: fact AI errors - what they are and when
sql: SELECT substr(data,1,160) d, COUNT(*) n FROM events WHERE type='fact_llm_error' AND ts >= datetime('now','-24 hours') GROUP BY substr(data,1,60) ORDER BY n DESC LIMIT 6
sql: SELECT strftime('%m-%d %H', ts) h, COUNT(*) n FROM events WHERE type='fact_llm_error' AND ts >= datetime('now','-24 hours') GROUP BY h ORDER BY h
sql: SELECT note, COUNT(*) n, ROUND(SUM(cost_usd),2) usd, MAX(ts) last FROM spend WHERE provider='llm' AND ts >= datetime('now','-24 hours') GROUP BY note ORDER BY n DESC
