sql: SELECT state, COALESCE(skipped,'-') skipped, COUNT(*) n, SUM(site IS NOT NULL) sites FROM ch_bulk WHERE sic='98000' GROUP BY state, skipped
sql: SELECT COUNT(*) n, COUNT(DISTINCT care_of) agents, MIN(snapshot) s0, MAX(snapshot) s1 FROM ch_bulk WHERE sic='98000'
sql: SELECT via, COUNT(*) n, MIN(incorporated) first_inc, MAX(incorporated) last_inc FROM new_blocks GROUP BY via ORDER BY n DESC
sql: SELECT name, postcode, via, incorporated FROM new_blocks WHERE agent_key IS NULL ORDER BY incorporated DESC LIMIT 60
sql: SELECT date(ts) d, COUNT(*) runs, SUM(json_extract(data,'$.companies')) companies, SUM(json_extract(data,'$.skip_rmc')) skip_rmc, SUM(json_extract(data,'$.skip_name')) skip_name, SUM(json_extract(data,'$.looked_up')) looked_up, SUM(json_extract(data,'$.new')) new FROM events WHERE type='ch_run' GROUP BY d ORDER BY d DESC LIMIT 6
sql: SELECT date(ts) d, COUNT(*) runs, SUM(json_extract(data,'$.companies')) companies, SUM(json_extract(data,'$.skip_rmc')) skip_rmc, SUM(json_extract(data,'$.looked_up')) looked_up, SUM(json_extract(data,'$.new')) new FROM events WHERE type='ch_bulk_run' GROUP BY d ORDER BY d DESC LIMIT 6
sql: SELECT COUNT(*) slices, SUM(last_run IS NOT NULL) ran, SUM(runs) runs, SUM(found) found, SUM(retired) retired FROM keywords WHERE source='companies_house' AND query LIKE 'sic:98000 %'
sql: SELECT k.id, k.query, k.runs, k.found, k.last_run, (SELECT value FROM kv WHERE key='ch_cursor:'||k.id) cur FROM keywords k WHERE k.source='companies_house' AND k.query LIKE 'sic:98000 %' ORDER BY k.runs DESC, k.id LIMIT 60
sql: SELECT status, COALESCE(substr(reject_reason,1,70),'-') r, COUNT(*) n FROM firms WHERE name LIKE '%RTM%' OR name LIKE '%RIGHT TO MANAGE%' OR name LIKE '%RESIDENTS%' OR name LIKE '%FREEHOLD%' OR firm_type LIKE '%RMC%' OR firm_type LIKE '%residents%' GROUP BY status, r ORDER BY n DESC LIMIT 40
sql: SELECT id, name, domain, source, segment, firm_type, status, substr(reject_reason,1,80) r FROM firms WHERE name LIKE '%RTM%' OR name LIKE '%RIGHT TO MANAGE%' OR name LIKE '%RESIDENTS%' OR name LIKE '%FREEHOLD%' ORDER BY id DESC LIMIT 40
sql: SELECT status, channel, COUNT(*) n FROM firms WHERE firm_type LIKE 'managing agent (c/o%' OR firm_type LIKE 'managing agent (%block companies%' GROUP BY status, channel ORDER BY n DESC
sql: SELECT COUNT(*) agents, SUM(blocks) blocks, SUM(firm_id IS NOT NULL) with_firm, SUM(state='done') done FROM ch_agents WHERE state NOT IN ('stale','merged')
sql: SELECT COUNT(*) FROM kv WHERE key LIKE 'ch_agent:%'
sql: SELECT key, value FROM kv WHERE key LIKE 'finder_used:%:2026-12-16' OR key LIKE 'guess_officers:2026-12-1%'
leadbot finder.ch_names --code 98000 --pages 3
