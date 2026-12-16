sql: SELECT key, value FROM app_settings WHERE key LIKE '%block%' OR key LIKE '%line%' OR key LIKE '%message_set%'
sql: SELECT count(*), sum(firm_id IS NOT NULL), sum(firm_id IS NOT NULL AND blocks >= 3), sum(firm_id IS NOT NULL AND blocks >= 3 AND blocks < 20), sum(blocks >= 3) FROM ch_agents
sql: SELECT f.status, f.channel, count(*) FROM ch_agents a JOIN firms f ON f.id = a.firm_id WHERE a.blocks >= 3 GROUP BY 1, 2 ORDER BY 3 DESC
sql: SELECT m.channel, m.kind, m.status, m.personal_line, count(*) FROM messages m JOIN ch_agents a ON a.firm_id = m.firm_id WHERE a.blocks >= 3 GROUP BY 1, 2, 3, 4
sql: SELECT a.blocks, f.name, f.channel, f.status, m.variant, m.personal_line, length(m.body) FROM messages m JOIN ch_agents a ON a.firm_id = m.firm_id JOIN firms f ON f.id = m.firm_id WHERE a.blocks >= 3 AND m.channel = 'form' LIMIT 10
sql: SELECT count(*) FROM messages WHERE body LIKE '%Companies House lists%'
sql: SELECT status, count(*), max(created_at) FROM messages WHERE personal_line = 1 GROUP BY 1
