# ENH1: block-manager gap filler - what is left (read-only)
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key IN ('ch_bulk_snapshot','new_companies_last','ch_agents_refreshed','yield_quota')
sql: SELECT state, SUM(firm_id IS NOT NULL) with_firm, SUM(site IS NOT NULL) with_site, COUNT(*) n, SUM(blocks) blocks, SUM(blocks>=5) big5, SUM(blocks>=2) b2 FROM ch_agents GROUP BY state
sql: SELECT COUNT(*) rmc, SUM(care_of IS NULL OR care_of='') no_care_of, SUM(incorporated >= '2026-11-15') inc_recent, MAX(incorporated) latest_inc, MAX(snapshot) snap FROM ch_bulk WHERE sic='98000'
sql: SELECT COUNT(*) all_rows, SUM(snapshot IS NULL) from_api, MAX(incorporated) latest_inc, SUM(incorporated >= '2026-12-01') inc_dec FROM ch_bulk
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type IN ('new_companies','agents_run','agents_reopened','new_blocks') ORDER BY id DESC LIMIT 12
sql: SELECT f.status, COUNT(*) n, SUM(f.channel='form') forms FROM firms f WHERE f.firm_type LIKE 'managing agent%' GROUP BY f.status
sql: SELECT blocks, label, state, firm_id, site FROM ch_agents WHERE state='done' AND firm_id IS NULL ORDER BY blocks DESC LIMIT 25
sql: SELECT COUNT(*) n FROM sqlite_master WHERE name='new_blocks'
