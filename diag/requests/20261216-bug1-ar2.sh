# BUG1 area misses: what ENH1's sweep did, and the 3-day area rejects decided again today (read-only)
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type IN ('area_sweep') ORDER BY id DESC LIMIT 6
sql: SELECT value, COUNT(*) n FROM kv WHERE key LIKE 'area1:%' GROUP BY value='no' ORDER BY n DESC
sql: SELECT key, value FROM kv WHERE key LIKE 'area_sweep_%'
sql: SELECT f.status, COUNT(*) n FROM firms f WHERE f.id IN (SELECT firm_id FROM events WHERE type='area_requeued') GROUP BY f.status
leadbot checker.area --report --days 3 --examples 30 --fetch-extra
