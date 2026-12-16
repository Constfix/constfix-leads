sql: SELECT id, firm_id, category, from_addr, subject, length(snippet) len, substr(snippet,1,900) snip FROM replies WHERE id IN (49,50,48,42)
sql: SELECT kind, value, reason, source, created_at FROM suppression WHERE source IN ('reply','approved') ORDER BY id DESC LIMIT 20
sql: SELECT id, name, status, channel, reject_reason FROM firms WHERE id IN (4019,4046,2290,1789,2987,1392,3254,771)
