# SUPPLY1: CH yield after tunables v10 (live 10:14-10:16 UTC) - read-only
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%:2026-12-16'
sql: SELECT COUNT(*) runs, SUM(json_extract(data,'$.companies')) companies, SUM(json_extract(data,'$.skip_name')) skip_name, SUM(json_extract(data,'$.looked_up')) looked_up, SUM(json_extract(data,'$.guessed')) guessed, SUM(json_extract(data,'$.new')) new, MIN(ts) first, MAX(ts) last FROM events WHERE type='ch_run' AND ts >= '2026-12-16 10:14'
sql: SELECT COUNT(*) runs, SUM(json_extract(data,'$.companies')) companies, SUM(json_extract(data,'$.skip_name')) skip_name, SUM(json_extract(data,'$.looked_up')) looked_up, SUM(json_extract(data,'$.guessed')) guessed, SUM(json_extract(data,'$.new')) new FROM events WHERE type='ch_run' AND ts >= '2026-12-16 04:00' AND ts < '2026-12-16 08:30'
sql: SELECT COALESCE(substr(source,1,instr(source||':',':')-1),'-') src, COUNT(*) n FROM firms WHERE created_at >= '2026-12-16 10:14' GROUP BY src ORDER BY n DESC
sql: SELECT COALESCE(substr(f.source,1,instr(f.source||':',':')-1),'-') src, json_extract(e.data,'$.channel') ch, COUNT(*) n FROM events e JOIN firms f ON f.id=e.firm_id WHERE e.type='verified' AND e.ts >= '2026-12-16 10:14' GROUP BY src, ch
sql: SELECT COUNT(*) FROM firms WHERE status IN ('found','checking')
sql: SELECT k.segment, SUM(k.last_run IS NULL) never, SUM(k.last_run >= '2026-12-16 10:14') run_since FROM keywords k WHERE k.source='companies_house' GROUP BY k.segment
leadbot supply --report
