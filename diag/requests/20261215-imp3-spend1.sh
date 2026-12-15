# IMP3: AI spend this month by day and purpose (for the spend guard)
sql: SELECT substr(ts,1,10) day, COUNT(*) calls, ROUND(SUM(cost_usd),3) usd FROM spend WHERE provider='llm' AND ts >= '2026-12-01' GROUP BY day ORDER BY day
sql: SELECT COALESCE(note,'?') purpose, COUNT(*) calls, ROUND(SUM(cost_usd),3) usd FROM spend WHERE provider='llm' AND ts >= datetime('now','-24 hours') GROUP BY purpose ORDER BY usd DESC
sql: SELECT substr(ts,1,13) hour, COUNT(*) calls, ROUND(SUM(cost_usd),3) usd FROM spend WHERE provider='llm' AND ts >= datetime('now','-6 hours') GROUP BY hour ORDER BY hour
