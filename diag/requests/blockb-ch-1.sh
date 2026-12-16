sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%2026-12-16' ORDER BY key
sql: SELECT substr(ts,1,13) hr, source, COUNT(*) n FROM events WHERE type='found' AND ts >= '2026-12-16 10:00:00' GROUP BY hr, source ORDER BY hr, n DESC
sql: SELECT substr(ts,1,13) hr, source, json_extract(data,'$.status') st, COUNT(*) n FROM events WHERE type='source_error' AND ts >= '2026-12-16 12:00:00' GROUP BY hr, source, st ORDER BY hr
sql: SELECT key, value FROM kv WHERE key LIKE 'job_last:%' AND (key LIKE '%disc%' OR key LIKE '%find%' OR key LIKE '%rmc%' OR key LIKE '%ico%' OR key LIKE '%agent%' OR key LIKE '%bulk%' OR key LIKE '%safeagent%' OR key LIKE '%rsh%')
sql: SELECT ts, type, substr(data,1,300) d FROM events WHERE type IN ('ch_run','ch_bulk_run','discovery_run','finder_run','find_run') ORDER BY id DESC LIMIT 8
sql: SELECT type, COUNT(*) n, MAX(ts) FROM events WHERE ts >= '2026-12-16 13:00:00' AND (type LIKE 'job_fail%' OR type LIKE '%halt%' OR type LIKE '%quota%' OR type LIKE 'supply%') GROUP BY type
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type='job_failed' AND ts >= '2026-12-16 13:00:00' ORDER BY id DESC LIMIT 6
sql: SELECT key, substr(value,1,300) v FROM kv WHERE key IN ('finder_ch_stats:2026-12-16','finder_bulk_stats:2026-12-16','hygiene_ch_requests:2026-12-16') OR key LIKE 'officer_lookups:%'
logs leadbot --since 60m --tail 300 --grep companies|Companies|discover|429|finder|quota
