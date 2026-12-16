# SUPPLY1: Companies House search slices - why the 8,000 budget is unused (read-only)
sql: SELECT segment, COUNT(*) n, SUM(retired) retired, SUM(weight=0) w0, SUM(last_run IS NULL) never, SUM(last_run >= datetime('now','-14 days')) cooling, SUM(last_run < datetime('now','-14 days')) due, SUM(found) found FROM keywords WHERE source='companies_house' GROUP BY segment
sql: SELECT json_extract(data,'$.query') q, COUNT(*) n, MAX(ts) last FROM events WHERE type='ch_slice_capped' GROUP BY q ORDER BY n DESC LIMIT 30
sql: SELECT k.query, k.runs, k.found, k.verified, substr(k.last_run,1,16) lr, (SELECT value FROM kv WHERE key='ch_cursor:'||k.id) cur FROM keywords k WHERE k.source='companies_house' AND k.query LIKE '% London' ORDER BY k.found DESC LIMIT 30
sql: SELECT COUNT(*) FROM kv WHERE key LIKE 'ch_seen:%'
sql: SELECT substr(ts,1,16) t, type, substr(data,1,160) d FROM events WHERE type IN ('started','deployed','bot_started','updater') AND ts >= '2026-12-16 02:00' ORDER BY ts LIMIT 20
sql: SELECT k.query, k.found, k.verified, substr(k.last_run,1,16) lr FROM keywords k WHERE k.source='companies_house' AND k.retired=0 AND k.weight>0 AND (k.last_run IS NULL OR k.last_run < datetime('now','-14 days')) LIMIT 20
sql: SELECT substr(ts,1,13) hr, COUNT(*) n, SUM(json_extract(data,'$.new')) new FROM events WHERE type='ch_run' AND ts >= '2026-12-15 00:00' GROUP BY hr ORDER BY hr
