# ARMA / IRPM = TPI (merged 2022): current yield of the TPI member directory source
sql: SELECT status, COUNT(*) n FROM firms WHERE source='directory:tpi' GROUP BY status ORDER BY n DESC
sql: SELECT substr(query,40,60) q, found, last_run FROM keywords WHERE source='directory:tpi'
sql: SELECT COUNT(DISTINCT m.firm_id) n FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.source='directory:tpi' AND m.status='sent'
sql: SELECT f.name, a.blocks, f.status FROM ch_agents a JOIN firms f ON f.id=a.firm_id WHERE f.source='directory:tpi' ORDER BY a.blocks DESC LIMIT 10
sql: SELECT COUNT(*) n FROM firms WHERE source='forms_used' AND (firm_type LIKE '%block%' OR name LIKE '%block%' OR name LIKE '%estate management%')
