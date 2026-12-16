# BUG1 supply: Companies House right after release-20261216-0732 (deployed 03:38:16 UTC) - read-only
version
sql: SELECT ts, substr(data,1,400) d FROM events WHERE type IN ('ch_run','ch_slice_capped') AND ts >= '2026-12-16 03:30:00' ORDER BY id
sql: SELECT ts, substr(data,1,400) d FROM events WHERE type='source_error' AND source='companies_house' AND ts >= '2026-12-16 03:38:00' ORDER BY id
sql: SELECT substr(created_at,1,16) m, source, COUNT(*) n FROM firms WHERE created_at >= '2026-12-16 03:00:00' GROUP BY m, source ORDER BY m
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='discovery_run' AND ts >= '2026-12-16 03:38:00' ORDER BY id
sql: SELECT key, value FROM kv WHERE key LIKE 'ch_fail:%' AND value != '' LIMIT 20
