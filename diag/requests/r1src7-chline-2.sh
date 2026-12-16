sql: SELECT m.id, m.created_at, m.variant, m.personal_line, a.blocks, a.done_at, f.name FROM messages m JOIN ch_agents a ON a.firm_id = m.firm_id JOIN firms f ON f.id = m.firm_id WHERE a.blocks >= 3 ORDER BY m.created_at
sql: SELECT min(created_at) FROM messages WHERE personal_line = 1
sql: SELECT count(*), sum(f.company_no IS NOT NULL) FROM ch_agents a LEFT JOIN firms f ON f.id = a.firm_id WHERE a.blocks >= 3
sql: SELECT count(DISTINCT f.id) FROM firms f JOIN ch_agents a ON a.firm_id IS NULL AND a.blocks >= 3 AND a.key = lower(f.name) WHERE f.status IN ('verified', 'contacted')
sql: SELECT state, count(*), sum(site IS NOT NULL) FROM ch_agents WHERE blocks >= 3 GROUP BY 1
sql: SELECT source, count(*), sum(status IN ('verified', 'contacted', 'replied')), sum(channel = 'form' AND status IN ('verified', 'contacted', 'replied')) FROM firms WHERE source IN ('rmc_self', 'ch_bulk', 'companies_house', 'ico', 'rsh', 'award') GROUP BY 1
sql: SELECT sic, count(*) AS rows_n, sum(site IS NOT NULL) AS sites FROM ch_bulk WHERE incorporated LIKE '__/__/2026' OR incorporated LIKE '__/__/2025' GROUP BY 1 ORDER BY 2 DESC LIMIT 8
sql: SELECT f.firm_type, count(*), sum(f.status IN ('verified', 'contacted', 'replied')), sum(f.channel = 'form' AND f.status IN ('verified', 'contacted', 'replied')) FROM firms f WHERE f.source = 'ch_bulk' GROUP BY 1 ORDER BY 2 DESC LIMIT 12
