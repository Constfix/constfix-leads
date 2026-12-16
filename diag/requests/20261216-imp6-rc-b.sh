# IMP6: has job 'rsh' run on B11? (read-only)
sql: SELECT key, value FROM kv WHERE key IN ('job_last:rsh','job_last:ico','rsh_checked_on','rsh_url','rsh_last_load')
sql: SELECT type, substr(ts,1,19) t, substr(data,1,300) d FROM events WHERE (data LIKE '%"rsh"%' OR source='rsh') ORDER BY id DESC LIMIT 10
sql: SELECT key, value FROM tunables WHERE key LIKE '%rsh%' OR section='finder' LIMIT 20
sql: SELECT name FROM sqlite_master WHERE type='table' AND name='rsh_providers'
logs leadbot --since 70m --tail 40 --grep rsh
