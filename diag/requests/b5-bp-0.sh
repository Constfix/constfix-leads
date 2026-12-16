# B5 card D: today's Brave use before the pool measure (read-only)
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:brave:%2026-12-1%' ORDER BY key
sql: SELECT date(ts) AS day, COALESCE(note, '-') AS note, SUM(units) AS n, ROUND(SUM(cost_usd), 3) AS usd FROM spend WHERE provider = 'brave' AND ts >= '2026-12-15' GROUP BY 1, 2 ORDER BY 1, 3 DESC
sql: SELECT strftime('%Y-%m', ts) AS month, SUM(units), ROUND(SUM(cost_usd), 3) FROM spend WHERE provider = 'brave' AND ts >= '2026-11-01' GROUP BY 1
sql: SELECT sic, COUNT(*) FROM ch_bulk WHERE state = 'done' AND site IS NULL AND skipped IS NULL AND sic IN ('68310', '68320') GROUP BY sic
