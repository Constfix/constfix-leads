sql: SELECT id, ts, data FROM events WHERE type='ch_bulk_run' ORDER BY id DESC LIMIT 8
sql: SELECT ts, data FROM events WHERE type='discovery_run' ORDER BY id DESC LIMIT 4
sql: SELECT sic, state, COUNT(*) FROM ch_bulk GROUP BY sic, state ORDER BY 3 DESC LIMIT 40
sql: SELECT state, COUNT(*), SUM(firm_id IS NOT NULL), SUM(site IS NOT NULL), SUM(blocks) FROM ch_agents WHERE blocks>=3 GROUP BY state
sql: SELECT a.key, a.label, a.blocks, a.state, b.company_no, b.postcode, b.site, b.state, b.skipped, (SELECT id||':'||status||':'||COALESCE(channel,'') FROM firms f WHERE f.company_no=b.company_no) AS firm FROM ch_agents a JOIN ch_bulk b ON b.name_norm=a.key AND b.sic!='98000' WHERE a.blocks>=3 AND a.firm_id IS NULL AND a.state NOT IN ('stale','merged') ORDER BY a.blocks DESC
sql: SELECT a.key, a.label, a.blocks, f.id, f.name, f.status, f.channel, f.company_no FROM ch_agents a JOIN firms f ON upper(f.name) LIKE upper(a.label)||'%' WHERE a.blocks>=3 AND a.firm_id IS NULL AND a.state NOT IN ('stale','merged') ORDER BY a.blocks DESC LIMIT 80
sql: SELECT a.key, a.label, a.blocks, a.state, a.site, a.done_at FROM ch_agents a WHERE a.blocks>=3 AND a.firm_id IS NULL AND a.state NOT IN ('stale','merged') ORDER BY a.blocks DESC LIMIT 250
sql: SELECT reject_reason, COUNT(*) FROM firms WHERE status='rejected' AND checked_at >= datetime('now','-7 days') AND (reject_reason LIKE '%compet%' OR reject_reason LIKE '%installer%' OR reject_reason LIKE '%contractor%' OR reject_reason LIKE '%cleaning%') GROUP BY 1 ORDER BY 2 DESC LIMIT 30
