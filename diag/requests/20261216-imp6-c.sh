# IMP6: TPI coverage (keywords rows, directory source activity)
sql: SELECT id, substr(query,1,95) q, found, last_run, retired FROM keywords WHERE source='directory:tpi'
sql: SELECT source, COUNT(*) n, MAX(created_at) last FROM firms WHERE source LIKE 'directory:%' GROUP BY source
sql: SELECT key, substr(value,1,200) v FROM kv WHERE key LIKE 'tunable%' OR key LIKE 'directories%' LIMIT 10
sql: SELECT type, source, substr(data,1,200) d, ts FROM events WHERE source LIKE 'directory:%' ORDER BY id DESC LIMIT 10
leadbot tools.dircheck --source tpi --pages 3 --profiles 0
