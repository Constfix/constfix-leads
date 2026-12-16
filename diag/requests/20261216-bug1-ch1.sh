# BUG1 supply: why Companies House search answers HTTP 500 every 2 min since ~22:00 UTC 15 Dec (read-only)
sql: SELECT substr(ts,1,13) hr, source, substr(data,1,120) d, COUNT(*) n FROM events WHERE type='source_error' AND ts >= '2026-12-15 08:00' GROUP BY hr, source, d ORDER BY hr
sql: SELECT ts, substr(data,1,500) d FROM events WHERE type='ch_run' AND ts >= '2026-12-15 08:00' ORDER BY id LIMIT 400
sql: SELECT k.id, k.query, k.segment, k.weight, k.verified, k.positive, k.found, k.runs, k.last_run, k.retired, kv.value cur FROM keywords k LEFT JOIN kv ON kv.key='ch_cursor:'||k.id WHERE k.source='companies_house' AND (CAST(COALESCE(kv.value,'0') AS INTEGER) > 0 OR k.last_run >= '2026-12-14' OR k.retired=1) ORDER BY CAST(COALESCE(kv.value,'0') AS INTEGER) DESC, k.id LIMIT 300
sql: SELECT COUNT(*) n, SUM(retired) retired, SUM(weight>0) live, SUM(last_run IS NOT NULL) ran, SUM(last_run >= datetime('now','-14 days')) cooling FROM keywords WHERE source='companies_house'
sql: SELECT key, value FROM kv WHERE key IN ('ch_keywords_sig') OR key LIKE 'finder_ch_stats:%' OR key LIKE 'finder_used:ch_requests:%' ORDER BY key
