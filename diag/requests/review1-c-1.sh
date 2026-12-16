# REVIEW1 read-only checks, round 3: relinked agents and the block firm with only directors@
sql: SELECT a.key, a.label, a.blocks, a.relink, f.id, f.name, f.domain, f.postcode, f.status, f.channel FROM ch_agents a JOIN firms f ON f.id=a.firm_id WHERE a.relink LIKE 'link%' ORDER BY a.blocks DESC LIMIT 30
sql: SELECT json_extract(data,'$.how') how, COUNT(*) n FROM events WHERE type='agent_relinked' GROUP BY 1
sql: SELECT f.id, f.name, f.domain, f.firm_type, f.segment, f.check_score, f.score, f.is_corporate FROM firms f WHERE f.id IN (4039, 4250, 4251)
sql: SELECT m.firm_id, m.channel, m.kind, m.status, m.sent_at, m.mailbox FROM messages m WHERE m.firm_id IN (SELECT id FROM firms WHERE source='rmc_self')
