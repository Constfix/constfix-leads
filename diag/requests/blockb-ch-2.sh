sql: SELECT retired, (last_run IS NOT NULL AND last_run >= datetime('now','-14 days')) cooling, weight > 0 w, COUNT(*) n, MAX(last_run) last FROM keywords WHERE source='companies_house' GROUP BY retired, cooling, w
sql: SELECT segment, COUNT(*) n, SUM(retired=0 AND weight>0 AND (last_run IS NULL OR last_run < datetime('now','-14 days'))) ready FROM keywords WHERE source='companies_house' GROUP BY segment
sql: SELECT substr(last_run,1,13) hr, COUNT(*) n FROM keywords WHERE source='companies_house' AND last_run >= '2026-12-16 00:00:00' GROUP BY hr ORDER BY hr
sql: SELECT state, COALESCE(skipped,'-') sk, COUNT(*) n FROM ch_bulk GROUP BY state, sk ORDER BY n DESC LIMIT 12
sql: SELECT ts, substr(data,1,600) d FROM events WHERE type='discovery_run' ORDER BY id DESC LIMIT 1
sql: SELECT ts, substr(data,1,400) d FROM events WHERE type='supply' ORDER BY id DESC LIMIT 1
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:ch_requests:%2026-12-16' OR key LIKE 'finder_used:directory_pages:%2026-12-16' ORDER BY key
