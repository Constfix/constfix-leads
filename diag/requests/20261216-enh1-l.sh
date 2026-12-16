# ENH1: stale managing-agent rows vs current ones (read-only)
sql: SELECT key, label, blocks, new_blocks, gained, state, firm_id, site, refreshed_at FROM ch_agents WHERE state='stale' ORDER BY blocks DESC LIMIT 300
sql: SELECT key, blocks, state, firm_id, COALESCE(site,'') site FROM ch_agents WHERE state!='stale' ORDER BY key LIMIT 500
sql: SELECT key, blocks, state, firm_id, COALESCE(site,'') site FROM ch_agents WHERE state!='stale' ORDER BY key LIMIT 500 OFFSET 500
sql: SELECT key, blocks, state, firm_id, COALESCE(site,'') site FROM ch_agents WHERE state!='stale' ORDER BY key LIMIT 500 OFFSET 1000
sql: SELECT COUNT(*) n, SUM(sic='98000') rmc FROM ch_bulk
