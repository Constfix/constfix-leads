sql: SELECT id, query, segment, weight, runs, last_run FROM keywords WHERE source='companies_house' AND retired=0 AND weight>0 AND last_run IS NULL LIMIT 40
sql: SELECT key, value FROM kv WHERE key LIKE 'job_last:new_%' OR key LIKE 'job_last:%director%' OR key LIKE 'job_last:discovery%'
sql: SELECT type, COUNT(*) n, MAX(ts) FROM events WHERE ts >= '2026-12-16 12:00:00' AND (type LIKE 'new_compan%' OR type LIKE 'directory%' OR type LIKE 'dir_%') GROUP BY type
sql: SELECT ts, substr(data,1,300) d FROM events WHERE type IN ('directories_run','directory_run','dir_run') ORDER BY id DESC LIMIT 3
sql: SELECT keyword, COUNT(*) n FROM firms WHERE source LIKE 'directory:%' AND created_at >= '2026-12-16 00:00:00' GROUP BY keyword ORDER BY n DESC LIMIT 10
sql: SELECT substr(key,1,60) k, substr(value,1,80) v FROM kv WHERE key LIKE 'dir_cursor%' OR key LIKE 'directory_cursor%' OR key LIKE 'dir:%cursor%' LIMIT 20
