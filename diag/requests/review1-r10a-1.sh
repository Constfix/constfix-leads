# REVIEW1 r10: the Ray-approved prospect batch (its own send path) - approved? how far? prospect #4's status
sql: SELECT key, value FROM kv WHERE key='prospects_ok' OR key LIKE 'prospect:%' ORDER BY key LIMIT 40
sql: SELECT m.status, COUNT(*) n, MAX(m.created_at) last FROM messages m WHERE m.kind='prospect' GROUP BY 1
sql: SELECT m.status, substr(c.email,1,instr(c.email,'@')-1) local_part, m.blocked_reason FROM messages m JOIN contacts c ON c.id=m.contact_id WHERE m.kind='prospect' AND c.is_generic=0
