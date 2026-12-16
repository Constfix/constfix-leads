sql: SELECT f.id, substr(f.name,1,40) AS name, f.domain, f.status, f.channel, f.big_blocks, f.firm_type, round(f.score,3) AS score, f.source, substr(f.checked_at,1,16) AS checked, (SELECT COUNT(*) FROM contact_history h WHERE h.domain=f.domain) AS hist, (SELECT GROUP_CONCAT(h.source || ':' || h.contacted_on) FROM contact_history h WHERE h.domain=f.domain) AS hist_src, (SELECT COUNT(*) FROM messages m WHERE m.firm_id=f.id) AS msgs, (SELECT COUNT(*) FROM replies r WHERE r.firm_id=f.id) AS replies, (SELECT COUNT(*) FROM contacts c WHERE c.firm_id=f.id AND c.dead=0) AS contacts FROM firms f WHERE f.id IN (143, 1302, 335, 367)
sql: SELECT substr(value,1,450) AS v FROM kv WHERE key='deliverability_last'
sql: SELECT substr(value,451,450) AS v FROM kv WHERE key='deliverability_last'
sql: SELECT substr(value,901,450) AS v FROM kv WHERE key='deliverability_last'
sql: SELECT COUNT(*) n FROM firms f WHERE f.channel='email' AND f.status IN ('verified','contacted') AND f.big_blocks IS NULL AND EXISTS (SELECT 1 FROM ch_agents a WHERE a.firm_id=f.id AND a.blocks >= 15)
version
