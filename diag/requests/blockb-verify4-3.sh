sql: SELECT value, COUNT(*) n FROM kv WHERE key LIKE 'sic_only:%' GROUP BY value
sql: SELECT f.status, f.channel, COUNT(*) n FROM firms f WHERE f.firm_type='property / block management (SIC 68320)' GROUP BY f.status, f.channel ORDER BY n DESC
sql: SELECT COUNT(*) n FROM firms f WHERE f.status='verified' AND f.firm_type='property / block management (SIC 68320)' AND EXISTS (SELECT 1 FROM events e WHERE e.firm_id=f.id AND e.type='verified' AND json_extract(e.data,'$.segment_from')='record')
sql: SELECT key, value FROM kv WHERE key IN ('job_last:recheck','job_last:hygiene')
sql: SELECT ts, substr(data,1,200) d FROM events WHERE type='job_failed' AND data LIKE '%recheck%' ORDER BY id DESC LIMIT 3
