# ENH1: why discovery finds 0 now (read-only)
sql: SELECT source, substr(json_extract(data,'$.error'),1,30) err, substr(json_extract(data,'$.msg'),1,120) msg, COUNT(*) n, MAX(ts) last FROM events WHERE type='source_error' AND ts >= datetime('now','-1 days') GROUP BY source, err, msg ORDER BY n DESC LIMIT 20
sql: SELECT date(created_at) d, COALESCE(source,'-') src, COUNT(*) n FROM firms WHERE created_at >= datetime('now','-4 days') GROUP BY d, src ORDER BY d DESC, n DESC LIMIT 60
sql: SELECT state, sic, COUNT(*) n FROM ch_bulk GROUP BY state, sic ORDER BY state, n DESC LIMIT 40
sql: SELECT ts, substr(data,1,600) d FROM events WHERE type='discovery_run' AND json_extract(data,'$.new') > 0 ORDER BY id DESC LIMIT 4
sql: SELECT substr(json_extract(data,'$.plan'),1,600) p FROM events WHERE type='discovery_run' ORDER BY id DESC LIMIT 1
sql: SELECT key, value FROM kv WHERE key LIKE 'dir_blocked:%' OR key LIKE 'dir_cursor:%' OR key LIKE 'budget%' OR key LIKE 'ch_bulk_load%' LIMIT 40
sql: SELECT source, COUNT(*) n, SUM(retired) retired, SUM(last_run >= datetime('now','-14 days')) cooling, MAX(last_run) last FROM keywords GROUP BY source ORDER BY n DESC LIMIT 30
sql: SELECT type, COUNT(*) n, MAX(ts) FROM events WHERE ts >= datetime('now','-1 days') AND (type LIKE 'source%' OR type LIKE 'discovery%' OR type LIKE 'ch_bulk%' OR type LIKE 'directory%') GROUP BY type
