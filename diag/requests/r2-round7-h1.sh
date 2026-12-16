sql: SELECT state, COUNT(*), MIN(snapshot), MAX(snapshot), MAX(done_at) FROM ch_bulk GROUP BY 1
sql: SELECT key, substr(value,1,200) FROM kv WHERE key IN ('ch_bulk_snapshot','ch_bulk_job_at','ch_bulk_loaded','ch_bulk_load_state') OR key LIKE 'ch_bulk_part%' OR key LIKE 'new_companies%' OR key LIKE 'gap_backfill%' ORDER BY key LIMIT 20
sql: SELECT type, substr(data,1,220), ts FROM events WHERE type IN ('new_companies_run','new_companies','ch_bulk_load','ch_bulk_loaded','gap_backfill','new_blocks_run') OR (type='source_error' AND source LIKE 'new_comp%') ORDER BY id DESC LIMIT 12
sql: SELECT substr(ts,1,13) h, COUNT(*) runs, SUM(json_extract(data,'$.new')) new, SUM(json_extract(data,'$.looked')) looked FROM events WHERE type='ch_run' AND ts > datetime('now','-30 hours') GROUP BY 1 ORDER BY 1
sql: SELECT substr(ts,1,13) h, COUNT(*), substr(MAX(data),1,200) FROM events WHERE type='ch_bulk_run' AND ts > datetime('now','-30 hours') GROUP BY 1 ORDER BY 1
sql: SELECT substr(created_at,1,13) h, source, COUNT(*) FROM firms WHERE source IN ('companies_house','ch_bulk') AND created_at > datetime('now','-36 hours') GROUP BY 1,2 ORDER BY 1
sql: SELECT COUNT(*) slices, SUM(retired) retired, SUM(runs>0) run, MAX(last_run) FROM keywords WHERE source='companies_house'
sql: SELECT substr(incorporated,7,4)||'-'||substr(incorporated,4,2) ym, COUNT(*) FROM ch_bulk WHERE incorporated LIKE '%/2026' OR incorporated LIKE '%/2025' GROUP BY 1 ORDER BY 1 DESC LIMIT 14
sql: SELECT substr(sic,1,5) s, COUNT(*) FROM ch_bulk WHERE incorporated LIKE '%/11/2026' OR incorporated LIKE '%/10/2026' GROUP BY 1 ORDER BY 2 DESC
sql: SELECT key, substr(value,1,120) FROM kv WHERE key LIKE 'ch_cursor:%' LIMIT 5
sql: SELECT COUNT(*) FROM kv WHERE key LIKE 'ch_seen:%'
sql: SELECT type, COUNT(*), MAX(ts) FROM events WHERE type LIKE '%ch%' AND ts > datetime('now','-12 hours') GROUP BY 1 ORDER BY 2 DESC LIMIT 15
