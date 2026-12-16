sql: SELECT substr(ts,1,10) d, SUM(units) u, COUNT(*) n FROM spend WHERE provider='brave' GROUP BY 1 ORDER BY 1 DESC LIMIT 12
sql: SELECT key, value FROM kv WHERE key LIKE 'gap_%' OR key LIKE 'finder_used:brave%' OR key LIKE 'ch_brave_fallback%' ORDER BY key DESC LIMIT 40
sql: SELECT type, source, COUNT(*) n, MAX(ts) last FROM events WHERE ts >= datetime('now','-3 days') AND (type IN ('gap_agents','agents_run','gap_backfill','agents_reopened') OR (type='source_error' AND (source LIKE 'ch_bulk%' OR source LIKE 'brave%'))) GROUP BY 1,2
sql: SELECT ts, source, substr(data,1,300) FROM events WHERE type='source_error' AND (source LIKE 'ch_bulk%' OR source LIKE 'brave%') ORDER BY id DESC LIMIT 8
sql: SELECT ts, substr(data,1,400) FROM events WHERE type='discovery_run' AND data LIKE '%brave%' ORDER BY id DESC LIMIT 3
sql: SELECT source, COUNT(*) n, MAX(created_at) last FROM firms WHERE source LIKE 'brave%' GROUP BY 1
sql: SELECT ts, substr(data,1,300) FROM events WHERE type='agents_run' ORDER BY id DESC LIMIT 5
sql: SELECT COUNT(*) n, SUM(blocks>=5) b5, SUM(blocks>=10) b10 FROM ch_agents WHERE state='done' AND firm_id IS NULL AND COALESCE(site,'')='' AND blocks>=3
sql: SELECT key, value FROM tunables WHERE key='all'
