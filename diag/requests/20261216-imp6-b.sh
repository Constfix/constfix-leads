# IMP6: why TPI firms are rejected; directory runs
sql: SELECT reject_reason, COUNT(*) n FROM firms WHERE source='directory:tpi' AND status='rejected' GROUP BY reject_reason ORDER BY n DESC LIMIT 20
sql: SELECT name, domain, substr(reject_reason,1,90) r FROM firms WHERE source='directory:tpi' AND status='rejected' ORDER BY id DESC LIMIT 25
sql: SELECT COUNT(*) n, MIN(created_at) first, MAX(created_at) last FROM firms WHERE source='directory:tpi'
sql: SELECT reject_reason, COUNT(*) n FROM firms WHERE source='directory:lca' AND status='rejected' GROUP BY reject_reason ORDER BY n DESC LIMIT 10
sql: SELECT type, substr(data,1,240) d, ts FROM events WHERE source LIKE 'directory%' AND type LIKE 'dir%' ORDER BY id DESC LIMIT 8
sql: SELECT key, value FROM kv WHERE key LIKE 'dir_%' ORDER BY key LIMIT 30
leadbot tools.dircheck --source tpi --pages 1 --profiles 0
